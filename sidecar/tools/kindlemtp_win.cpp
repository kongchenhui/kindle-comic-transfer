/*
 * kindlemtp.exe —— Windows 上的 Kindle MTP 传输助手。
 *
 * 与 macOS/Linux 的 libmtp 版本不同，Windows 上不能直接用 libusb 打开 Kindle：
 * 系统自带的 WPD（Windows Portable Devices）驱动已经占用了设备的 MTP 接口，
 * 换成 libusb 驱动需要用户额外装驱动（Zadig 等），不符合「开箱即用」。
 * 这里直接调用系统 WPD COM API（portabledeviceapi.h），不需要任何第三方软件。
 *
 * 命令：
 *   kindlemtp.exe detect
 *      只枚举 WPD 设备列表，不打开设备（不触发 MTP 会话）。输出 TSV：
 *      name\tvendor\tvid\tpid\tserial
 *   kindlemtp.exe send <本地文件> <远程文件夹，如 /documents>
 *      打开第一台 Kindle，找到目标文件夹，创建文件对象并写入数据。
 *      进度按与 libmtp 版本相同的格式输出：Progress: <已写> of <总数> (<百分比>%)
 */

#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#ifndef UNICODE
#define UNICODE
#endif
#ifndef _UNICODE
#define _UNICODE
#endif

#include <windows.h>
#include <objbase.h>
#include <portabledeviceapi.h>
#include <portabledevice.h>
#include <wrl/client.h>

#include <algorithm>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <cwchar>
#include <string>
#include <vector>

using Microsoft::WRL::ComPtr;

#pragma comment(lib, "ole32.lib")
#pragma comment(lib, "PortableDeviceGuids.lib")

namespace {

void writeUtf8(HANDLE handle, const std::wstring& text) {
    if (text.empty()) return;
    int needed = WideCharToMultiByte(CP_UTF8, 0, text.c_str(), (int)text.size(),
                                     nullptr, 0, nullptr, nullptr);
    if (needed <= 0) return;
    std::string bytes((size_t)needed, '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.c_str(), (int)text.size(),
                        &bytes[0], needed, nullptr, nullptr);
    DWORD written = 0;
    WriteFile(handle, bytes.data(), (DWORD)bytes.size(), &written, nullptr);
}

void outLine(const std::wstring& text) {
    writeUtf8(GetStdHandle(STD_OUTPUT_HANDLE), text + L"\r\n");
}

void errLine(const std::wstring& text) {
    writeUtf8(GetStdHandle(STD_ERROR_HANDLE), text + L"\r\n");
}

std::wstring lowerOf(std::wstring value) {
    for (auto& ch : value) {
        if (ch >= L'A' && ch <= L'Z') ch = (wchar_t)(ch - L'A' + L'a');
    }
    return value;
}

bool containsNoCase(const std::wstring& haystack, const std::wstring& needle) {
    return lowerOf(haystack).find(lowerOf(needle)) != std::wstring::npos;
}

void printHr(const wchar_t* context, HRESULT hr) {
    wchar_t* buffer = nullptr;
    DWORD length = FormatMessageW(
        FORMAT_MESSAGE_ALLOCATE_BUFFER | FORMAT_MESSAGE_FROM_SYSTEM | FORMAT_MESSAGE_IGNORE_INSERTS,
        nullptr, (DWORD)hr, MAKELANGID(LANG_NEUTRAL, SUBLANG_DEFAULT),
        (LPWSTR)&buffer, 0, nullptr);
    wchar_t code[32] = {0};
    swprintf(code, 32, L" (0x%08lX)", (unsigned long)hr);
    std::wstring line = context;
    line += code;
    if (length > 0 && buffer != nullptr) {
        std::wstring detail(buffer);
        while (!detail.empty() && (detail.back() == L'\r' || detail.back() == L'\n')) {
            detail.pop_back();
        }
        if (!detail.empty()) {
            line += L": ";
            line += detail;
        }
    }
    if (buffer != nullptr) LocalFree(buffer);
    errLine(line);
}

std::wstring managerString(IPortableDeviceManager* manager, PCWSTR deviceId, int which) {
    DWORD length = 0;
    HRESULT hr = E_FAIL;
    switch (which) {
        case 0: hr = manager->GetDeviceFriendlyName(deviceId, nullptr, &length); break;
        case 1: hr = manager->GetDeviceManufacturer(deviceId, nullptr, &length); break;
        default: hr = manager->GetDeviceDescription(deviceId, nullptr, &length); break;
    }
    if (FAILED(hr) || length == 0) return L"";

    std::wstring buffer(length + 1, L'\0');
    switch (which) {
        case 0: hr = manager->GetDeviceFriendlyName(deviceId, &buffer[0], &length); break;
        case 1: hr = manager->GetDeviceManufacturer(deviceId, &buffer[0], &length); break;
        default: hr = manager->GetDeviceDescription(deviceId, &buffer[0], &length); break;
    }
    if (FAILED(hr)) return L"";
    buffer.resize(wcslen(buffer.c_str()));
    return buffer;
}

int hexValue(wchar_t ch) {
    if (ch >= L'0' && ch <= L'9') return ch - L'0';
    if (ch >= L'a' && ch <= L'f') return ch - L'a' + 10;
    if (ch >= L'A' && ch <= L'F') return ch - L'A' + 10;
    return -1;
}

bool parseHex4(const std::wstring& text, size_t start, int& value) {
    if (start + 4 > text.size()) return false;
    int result = 0;
    for (size_t i = 0; i < 4; i++) {
        int digit = hexValue(text[start + i]);
        if (digit < 0) return false;
        result = result * 16 + digit;
    }
    value = result;
    return true;
}

void extractVidPid(const std::wstring& deviceId, int& vid, int& pid, std::wstring& serial) {
    std::wstring lower = lowerOf(deviceId);
    vid = 0;
    pid = 0;
    serial.clear();

    size_t pos = lower.find(L"vid_");
    if (pos != std::wstring::npos) parseHex4(lower, pos + 4, vid);
    pos = lower.find(L"pid_");
    if (pos != std::wstring::npos) parseHex4(lower, pos + 4, pid);

    // PnP 设备 ID 形如 \\?\usb#vid_1949&pid_0325#<serial>#{guid} 或
    // USB\VID_1949&PID_0325\<serial>，取既不是 vid/pid 也不是 GUID 的段。
    std::vector<std::wstring> parts;
    std::wstring current;
    for (wchar_t ch : deviceId) {
        if (ch == L'#' || ch == L'\\' || ch == L'/') {
            if (!current.empty()) parts.push_back(current);
            current.clear();
        } else {
            current.push_back(ch);
        }
    }
    if (!current.empty()) parts.push_back(current);

    for (const auto& part : parts) {
        std::wstring low = lowerOf(part);
        if (low.empty()) continue;
        if (low.find(L"vid_") != std::wstring::npos) continue;
        if (!low.empty() && low[0] == L'{') continue;
        if (low == L"usb" || low == L"wpdbusenum" || low == L"?" || low == L"??") continue;
        serial = part;
        break;
    }
}

struct DeviceInfo {
    std::wstring id;
    std::wstring name;
    std::wstring vendor;
    std::wstring serial;
    int vid = 0;
    int pid = 0;
};

HRESULT listKindles(std::vector<DeviceInfo>& devices) {
    devices.clear();

    ComPtr<IPortableDeviceManager> manager;
    HRESULT hr = CoCreateInstance(CLSID_PortableDeviceManager, nullptr,
                                  CLSCTX_INPROC_SERVER, IID_PPV_ARGS(manager.GetAddressOf()));
    if (FAILED(hr)) return hr;

    DWORD count = 0;
    hr = manager->GetDevices(nullptr, &count);
    if (FAILED(hr) || count == 0) return hr;

    std::vector<PWSTR> ids(count, nullptr);
    DWORD retrieved = count;
    hr = manager->GetDevices(ids.data(), &retrieved);
    if (FAILED(hr)) return hr;

    for (DWORD i = 0; i < retrieved; i++) {
        PWSTR rawId = ids[i];
        if (rawId == nullptr) continue;
        std::wstring deviceId(rawId);
        CoTaskMemFree(rawId);

        std::wstring name = managerString(manager.Get(), deviceId.c_str(), 0);
        std::wstring description = managerString(manager.Get(), deviceId.c_str(), 2);
        std::wstring manufacturer = managerString(manager.Get(), deviceId.c_str(), 1);

        bool isKindle = containsNoCase(deviceId, L"vid_1949")
            || containsNoCase(name, L"kindle")
            || containsNoCase(description, L"kindle");
        if (!isKindle) continue;

        DeviceInfo info;
        info.id = deviceId;
        info.name = !name.empty() ? name : (!description.empty() ? description : L"Kindle");
        info.vendor = !manufacturer.empty() ? manufacturer : L"Amazon";
        extractVidPid(deviceId, info.vid, info.pid, info.serial);
        devices.push_back(info);
    }

    return S_OK;
}

HRESULT openKindle(const std::wstring& deviceId, ComPtr<IPortableDevice>& device) {
    HRESULT hr = CoCreateInstance(CLSID_PortableDeviceFTM, nullptr,
                                  CLSCTX_INPROC_SERVER, IID_PPV_ARGS(device.GetAddressOf()));
    if (FAILED(hr)) return hr;

    ComPtr<IPortableDeviceValues> clientInfo;
    hr = CoCreateInstance(CLSID_PortableDeviceValues, nullptr,
                          CLSCTX_INPROC_SERVER, IID_PPV_ARGS(clientInfo.GetAddressOf()));
    if (FAILED(hr)) return hr;

    hr = clientInfo->SetStringValue(WPD_CLIENT_NAME, L"Kindle Comic Transfer");
    if (FAILED(hr)) return hr;
    hr = clientInfo->SetUnsignedIntegerValue(WPD_CLIENT_MAJOR_VERSION, 1);
    if (FAILED(hr)) return hr;
    hr = clientInfo->SetUnsignedIntegerValue(WPD_CLIENT_MINOR_VERSION, 0);
    if (FAILED(hr)) return hr;
    hr = clientInfo->SetUnsignedIntegerValue(WPD_CLIENT_REVISION, 0);
    if (FAILED(hr)) return hr;
    hr = clientInfo->SetUnsignedIntegerValue(WPD_CLIENT_SECURITY_QUALITY_OF_SERVICE,
                                             SECURITY_IMPERSONATION);
    if (FAILED(hr)) return hr;
    hr = clientInfo->SetUnsignedIntegerValue(WPD_CLIENT_DESIRED_ACCESS,
                                             GENERIC_READ | GENERIC_WRITE);
    if (FAILED(hr)) return hr;

    return device->Open(deviceId.c_str(), clientInfo.Get());
}

bool getObjectNameAndType(IPortableDeviceProperties* properties, const std::wstring& objectId,
                          std::wstring& name, GUID& contentType) {
    name.clear();
    contentType = GUID_NULL;

    ComPtr<IPortableDeviceValues> values;
    HRESULT hr = properties->GetValues(objectId.c_str(), nullptr, values.GetAddressOf());
    if (FAILED(hr) || !values) return false;

    PWSTR rawName = nullptr;
    if (SUCCEEDED(values->GetStringValue(WPD_OBJECT_NAME, &rawName)) && rawName != nullptr) {
        name = rawName;
        CoTaskMemFree(rawName);
    }
    values->GetGuidValue(WPD_OBJECT_CONTENT_TYPE, &contentType);
    return true;
}

bool isContainer(const GUID& contentType) {
    return IsEqualGUID(contentType, WPD_CONTENT_TYPE_FOLDER)
        || IsEqualGUID(contentType, WPD_CONTENT_TYPE_FUNCTIONAL_OBJECT);
}

bool skipFolder(const std::wstring& name) {
    std::wstring low = lowerOf(name);
    return low == L"system" || low == L"audible" || low == L"music"
        || low == L"fonts" || low == L"screenshots";
}

std::wstring findFolder(IPortableDeviceContent* content, IPortableDeviceProperties* properties,
                        const std::wstring& parentId, const std::wstring& target, int depth) {
    if (depth < 0) return L"";

    ComPtr<IEnumPortableDeviceObjectIDs> enumerator;
    HRESULT hr = content->EnumObjects(0, parentId.c_str(), nullptr, enumerator.GetAddressOf());
    if (FAILED(hr)) return L"";

    while (hr == S_OK) {
        PWSTR ids[16] = {nullptr};
        DWORD fetched = 0;
        hr = enumerator->Next(16, ids, &fetched);
        if (FAILED(hr)) break;

        for (DWORD i = 0; i < fetched; i++) {
            PWSTR rawChild = ids[i];
            ids[i] = nullptr;
            if (rawChild == nullptr) continue;
            std::wstring childId(rawChild);
            CoTaskMemFree(rawChild);

            std::wstring name;
            GUID contentType = GUID_NULL;
            if (!getObjectNameAndType(properties, childId, name, contentType)) continue;

            if (_wcsicmp(name.c_str(), target.c_str()) == 0 && isContainer(contentType)) {
                return childId;
            }
            if (depth > 0 && isContainer(contentType) && !skipFolder(name)) {
                std::wstring found = findFolder(content, properties, childId, target, depth - 1);
                if (!found.empty()) return found;
            }
        }
        if (fetched == 0) break;
    }
    return L"";
}

std::wstring baseNameOf(const std::wstring& path) {
    size_t pos = path.find_last_of(L"\\/");
    if (pos == std::wstring::npos) return path;
    return path.substr(pos + 1);
}

std::wstring folderNameOf(const std::wstring& remoteFolder) {
    std::wstring text = remoteFolder;
    while (!text.empty() && (text.front() == L'/' || text.front() == L'\\')) {
        text.erase(text.begin());
    }
    while (!text.empty() && (text.back() == L'/' || text.back() == L'\\')) {
        text.pop_back();
    }
    size_t pos = text.find_last_of(L"\\/");
    if (pos != std::wstring::npos) text = text.substr(pos + 1);
    return text.empty() ? L"documents" : text;
}

int cmdDetect() {
    std::vector<DeviceInfo> devices;
    HRESULT hr = listKindles(devices);
    if (FAILED(hr)) {
        printHr(L"kindlemtp: failed to enumerate portable devices", hr);
        return 1;
    }
    for (const auto& device : devices) {
        wchar_t numbers[64] = {0};
        swprintf(numbers, 64, L"\t%d\t%d\t", device.vid, device.pid);
        outLine(device.name + L"\t" + device.vendor + numbers + device.serial);
    }
    return 0;
}

int cmdSend(const std::wstring& localPath, const std::wstring& remoteFolder) {
    std::vector<DeviceInfo> devices;
    HRESULT hr = listKindles(devices);
    if (FAILED(hr)) {
        printHr(L"kindlemtp: failed to enumerate portable devices", hr);
        return 1;
    }
    if (devices.empty()) {
        errLine(L"kindlemtp: no Kindle devices found");
        return 1;
    }

    ComPtr<IPortableDevice> device;
    hr = openKindle(devices[0].id, device);
    if (FAILED(hr)) {
        printHr(L"kindlemtp: failed to open device", hr);
        return 1;
    }

    ComPtr<IPortableDeviceContent> content;
    hr = device->Content(content.GetAddressOf());
    if (FAILED(hr)) {
        printHr(L"kindlemtp: failed to get device content", hr);
        return 1;
    }

    ComPtr<IPortableDeviceProperties> properties;
    hr = content->Properties(properties.GetAddressOf());
    if (FAILED(hr)) {
        printHr(L"kindlemtp: failed to get device properties", hr);
        return 1;
    }

    const std::wstring target = folderNameOf(remoteFolder);
    std::wstring folderId = findFolder(content.Get(), properties.Get(),
                                       WPD_DEVICE_OBJECT_ID, target, 4);
    if (folderId.empty()) {
        errLine(L"kindlemtp: parent folder could not be found: /" + target);
        return 1;
    }

    HANDLE file = CreateFileW(localPath.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr,
                              OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE) {
        printHr(L"kindlemtp: failed to open local file", HRESULT_FROM_WIN32(GetLastError()));
        return 1;
    }

    LARGE_INTEGER size = {0};
    if (!GetFileSizeEx(file, &size)) {
        DWORD code = GetLastError();
        CloseHandle(file);
        printHr(L"kindlemtp: failed to get file size", HRESULT_FROM_WIN32(code));
        return 1;
    }

    const std::wstring fileName = baseNameOf(localPath);
    ComPtr<IPortableDeviceValues> objectProperties;
    hr = CoCreateInstance(CLSID_PortableDeviceValues, nullptr, CLSCTX_INPROC_SERVER,
                          IID_PPV_ARGS(objectProperties.GetAddressOf()));
    if (FAILED(hr)) {
        CloseHandle(file);
        printHr(L"kindlemtp: failed to create property bag", hr);
        return 1;
    }

    hr = objectProperties->SetStringValue(WPD_OBJECT_PARENT_ID, folderId.c_str());
    if (SUCCEEDED(hr)) {
        hr = objectProperties->SetStringValue(WPD_OBJECT_NAME, fileName.c_str());
    }
    if (SUCCEEDED(hr)) {
        hr = objectProperties->SetStringValue(WPD_OBJECT_ORIGINAL_FILE_NAME, fileName.c_str());
    }
    if (SUCCEEDED(hr)) {
        hr = objectProperties->SetGuidValue(WPD_OBJECT_CONTENT_TYPE, WPD_CONTENT_TYPE_GENERIC_FILE);
    }
    if (SUCCEEDED(hr)) {
        hr = objectProperties->SetGuidValue(WPD_OBJECT_FORMAT, WPD_OBJECT_FORMAT_UNSPECIFIED);
    }
    if (SUCCEEDED(hr)) {
        hr = objectProperties->SetUnsignedLargeIntegerValue(WPD_OBJECT_SIZE, (ULONGLONG)size.QuadPart);
    }
    if (FAILED(hr)) {
        CloseHandle(file);
        printHr(L"kindlemtp: failed to build object properties", hr);
        return 1;
    }

    ComPtr<IStream> stream;
    DWORD optimal = 0;
    hr = content->CreateObjectWithPropertiesAndData(objectProperties.Get(), stream.GetAddressOf(),
                                                    &optimal, nullptr);
    if (FAILED(hr)) {
        CloseHandle(file);
        errLine(L"Error sending file.");
        printHr(L"kindlemtp: failed to create object on device", hr);
        return 1;
    }

    DWORD chunk = 1024 * 1024;
    if (optimal > 0) {
        chunk = std::min<DWORD>(std::max<DWORD>(optimal, 4096), 1024 * 1024);
    }
    std::vector<BYTE> buffer(chunk);
    uint64_t total = (uint64_t)size.QuadPart;
    uint64_t sent = 0;
    int lastPercent = -1;
    bool ok = true;

    while (ok) {
        DWORD read = 0;
        if (!ReadFile(file, buffer.data(), chunk, &read, nullptr)) {
            DWORD code = GetLastError();
            ok = false;
            CloseHandle(file);
            errLine(L"Error sending file.");
            printHr(L"kindlemtp: failed to read local file", HRESULT_FROM_WIN32(code));
            return 1;
        }
        if (read == 0) break;

        DWORD written = 0;
        hr = stream->Write(buffer.data(), read, &written);
        if (FAILED(hr) || written != read) {
            ok = false;
            if (FAILED(hr)) {
                errLine(L"Error sending file.");
                printHr(L"kindlemtp: failed to write device stream", hr);
            } else {
                errLine(L"Error sending file.");
                errLine(L"kindlemtp: short write to device stream");
            }
            CloseHandle(file);
            return 1;
        }
        sent += read;
        if (total > 0) {
            int percent = (int)((sent * 100) / total);
            if (percent != lastPercent) {
                lastPercent = percent;
                wchar_t line[128] = {0};
                swprintf(line, 128, L"Progress: %llu of %llu (%d%%)",
                         (unsigned long long)sent, (unsigned long long)total, percent);
                outLine(line);
            }
        }
    }

    CloseHandle(file);
    if (!ok) return 1;

    hr = stream->Commit(0);
    if (FAILED(hr)) {
        errLine(L"Error sending file.");
        printHr(L"kindlemtp: failed to commit object", hr);
        return 1;
    }

    return 0;
}

void usage() {
    errLine(
        L"usage:\n"
        L"  kindlemtp detect\n"
        L"  kindlemtp send <local file> <remote folder, e.g. /documents>");
}

}  // namespace

int wmain(int argc, wchar_t** argv) {
    HRESULT hr = CoInitializeEx(nullptr, COINIT_MULTITHREADED);
    if (FAILED(hr)) {
        printHr(L"kindlemtp: failed to initialize COM", hr);
        return 1;
    }

    int code = 2;
    if (argc >= 2 && _wcsicmp(argv[1], L"detect") == 0) {
        code = cmdDetect();
    } else if (argc >= 4 && _wcsicmp(argv[1], L"send") == 0) {
        code = cmdSend(argv[2], argv[3]);
    } else {
        usage();
    }

    CoUninitialize();
    return code;
}
