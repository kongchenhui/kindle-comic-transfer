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
#include <unordered_map>
#include <utility>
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
    // 管道的单次写入可能只完成一部分；列表输出可能超过管道缓冲区。
    size_t offset = 0;
    while (offset < bytes.size()) {
        DWORD chunk = (DWORD)std::min<size_t>(bytes.size() - offset, 64 * 1024);
        DWORD written = 0;
        if (!WriteFile(handle, bytes.data() + offset, chunk, &written, nullptr) || written == 0) {
            return;
        }
        offset += written;
    }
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

/* ------------------------------------------------------------------ */
/* 设备书籍：library 输出 JSON，remove 从 stdin 读取删除目标             */
/* ------------------------------------------------------------------ */

std::wstring fromUtf8(const std::string& bytes) {
    if (bytes.empty()) return L"";
    int needed = MultiByteToWideChar(CP_UTF8, 0, bytes.data(), (int)bytes.size(), nullptr, 0);
    if (needed <= 0) return L"";
    std::wstring text((size_t)needed, L'\0');
    MultiByteToWideChar(CP_UTF8, 0, bytes.data(), (int)bytes.size(), &text[0], needed);
    return text;
}

std::wstring jsonQuote(const std::wstring& text) {
    std::wstring out = L"\"";
    for (wchar_t ch : text) {
        switch (ch) {
            case L'"': out += L"\\\""; break;
            case L'\\': out += L"\\\\"; break;
            case L'\b': out += L"\\b"; break;
            case L'\f': out += L"\\f"; break;
            case L'\n': out += L"\\n"; break;
            case L'\r': out += L"\\r"; break;
            case L'\t': out += L"\\t"; break;
            default:
                if (ch < 0x20) {
                    wchar_t escaped[8] = {0};
                    swprintf(escaped, 8, L"\\u%04x", (unsigned int)ch);
                    out += escaped;
                } else {
                    out.push_back(ch);
                }
        }
    }
    out += L"\"";
    return out;
}

bool endsWithNoCase(const std::wstring& text, const std::wstring& suffix) {
    if (text.size() < suffix.size()) return false;
    std::wstring tail = text.substr(text.size() - suffix.size());
    return _wcsicmp(tail.c_str(), suffix.c_str()) == 0;
}

struct DocFile {
    std::wstring id;
    std::wstring name;
    std::wstring folder;
    unsigned long long size = 0;
};

bool collectDocs(IPortableDeviceContent* content, IPortableDeviceProperties* properties,
                 const std::wstring& parentId, const std::wstring& folder,
                 int depth, std::vector<DocFile>& files) {
    if (depth < 0) return true;
    ComPtr<IEnumPortableDeviceObjectIDs> enumerator;
    HRESULT hr = content->EnumObjects(0, parentId.c_str(), nullptr, enumerator.GetAddressOf());
    if (FAILED(hr)) return false;

    while (hr == S_OK) {
        PWSTR ids[16] = {nullptr};
        DWORD fetched = 0;
        hr = enumerator->Next(16, ids, &fetched);
        if (FAILED(hr)) return false;
        for (DWORD i = 0; i < fetched; i++) {
            PWSTR rawChild = ids[i];
            ids[i] = nullptr;
            if (rawChild == nullptr) continue;
            std::wstring childId(rawChild);
            CoTaskMemFree(rawChild);

            std::wstring name;
            GUID contentType = GUID_NULL;
            if (!getObjectNameAndType(properties, childId, name, contentType)) continue;
            if (isContainer(contentType)) {
                if (name.empty() || name[0] == L'.' || endsWithNoCase(name, L".sdr")) continue;
                collectDocs(content, properties, childId, folder + L"/" + name, depth - 1, files);
                continue;
            }
            if (name.empty() || name[0] == L'.') continue;

            DocFile file;
            file.id = childId;
            file.name = name;
            file.folder = folder;

            ComPtr<IPortableDeviceValues> values;
            if (SUCCEEDED(properties->GetValues(childId.c_str(), nullptr, values.GetAddressOf()))
                && values) {
                ULONGLONG size = 0;
                if (SUCCEEDED(values->GetUnsignedLargeIntegerValue(WPD_OBJECT_SIZE, &size))) {
                    file.size = (unsigned long long)size;
                }
            }
            files.push_back(file);
        }
        if (fetched == 0) break;
    }
    return true;
}

bool findDocsRoot(IPortableDeviceContent* content, IPortableDeviceProperties* properties,
                  std::wstring& folderId) {
    folderId = findFolder(content, properties, WPD_DEVICE_OBJECT_ID, L"documents", 4);
    return !folderId.empty();
}

int cmdLibrary() {
    std::vector<DeviceInfo> devices;
    HRESULT hr = listKindles(devices);
    if (FAILED(hr) || devices.empty()) {
        if (FAILED(hr)) printHr(L"kindlemtp: failed to enumerate portable devices", hr);
        else errLine(L"kindlemtp: no Kindle devices found");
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

    std::wstring docsId;
    if (!findDocsRoot(content.Get(), properties.Get(), docsId)) {
        errLine(L"kindlemtp: documents folder not found");
        return 1;
    }
    std::vector<DocFile> files;
    if (!collectDocs(content.Get(), properties.Get(), docsId, L"/documents", 8, files)) {
        errLine(L"kindlemtp: failed to enumerate documents");
        return 1;
    }

    std::wstring json = L"{\"files\":[";
    for (size_t i = 0; i < files.size(); i++) {
        if (i > 0) json += L",";
        json += L"{\"id\":";
        json += jsonQuote(files[i].id);
        json += L",\"name\":";
        json += jsonQuote(files[i].name);
        json += L",\"folder\":";
        json += jsonQuote(files[i].folder);
        json += L",\"size\":" + std::to_wstring(files[i].size);
        json += L",\"modified\":0}";
    }
    json += L"]}";
    outLine(json);
    return 0;
}

int hexDigit(char ch) {
    if (ch >= '0' && ch <= '9') return ch - '0';
    if (ch >= 'a' && ch <= 'f') return ch - 'a' + 10;
    if (ch >= 'A' && ch <= 'F') return ch - 'A' + 10;
    return -1;
}

std::string percentDecode(const std::string& text) {
    std::string out;
    out.reserve(text.size());
    for (size_t i = 0; i < text.size(); i++) {
        if (text[i] == '%' && i + 2 < text.size()) {
            int high = hexDigit(text[i + 1]);
            int low = hexDigit(text[i + 2]);
            if (high >= 0 && low >= 0) {
                out.push_back((char)((high << 4) | low));
                i += 2;
                continue;
            }
        }
        out.push_back(text[i]);
    }
    return out;
}

std::string readAllStdin() {
    HANDLE input = GetStdHandle(STD_INPUT_HANDLE);
    std::string bytes;
    char buffer[8192];
    DWORD got = 0;
    while (ReadFile(input, buffer, sizeof(buffer), &got, nullptr) && got > 0) {
        bytes.append(buffer, got);
    }
    return bytes;
}

struct RemoveTarget {
    std::wstring id;
    std::wstring name;
    std::wstring folder;
    std::wstring coverIndex;
};


HRESULT deleteWpdObject(IPortableDeviceContent* content, const std::wstring& objectId) {
    ComPtr<IPortableDevicePropVariantCollection> objectIds;
    HRESULT hr = CoCreateInstance(CLSID_PortableDevicePropVariantCollection, nullptr,
                                  CLSCTX_INPROC_SERVER, IID_PPV_ARGS(objectIds.GetAddressOf()));
    if (FAILED(hr)) return hr;

    PROPVARIANT value = {};
    value.vt = VT_LPWSTR;
    value.pwszVal = const_cast<LPWSTR>(objectId.c_str());
    hr = objectIds->Add(&value);
    if (FAILED(hr)) return hr;

    ComPtr<IPortableDevicePropVariantCollection> results;
    return content->Delete(0, objectIds.Get(), results.GetAddressOf());
}

bool isEbookName(const std::wstring& name) {
    static const wchar_t* exts[] = {
        L".kfx", L".azw3", L".azw", L".mobi", L".prc", L".pdf",
        L".epub", L".txt", L".azw1", L".tpz", L".azw4", L".pobi", nullptr,
    };
    size_t dot = name.find_last_of(L'.');
    if (dot == std::wstring::npos || dot == 0) return false;
    std::wstring ext = lowerOf(name.substr(dot));
    for (int i = 0; exts[i] != nullptr; i++) {
        if (ext == exts[i]) return true;
    }
    return false;
}

std::wstring stemOf(const std::wstring& name) {
    size_t dot = name.find_last_of(L'.');
    if (dot == std::wstring::npos || dot == 0) return name;
    return name.substr(0, dot);
}

std::wstring findChildObject(IPortableDeviceContent* content,
                             IPortableDeviceProperties* properties,
                             const std::wstring& parentId, const std::wstring& name,
                             bool wantContainer) {
    ComPtr<IEnumPortableDeviceObjectIDs> enumerator;
    HRESULT hr = content->EnumObjects(0, parentId.c_str(), nullptr, enumerator.GetAddressOf());
    if (FAILED(hr) || !enumerator) return L"";
    while (hr == S_OK) {
        PWSTR ids[16] = {nullptr};
        DWORD fetched = 0;
        hr = enumerator->Next(16, ids, &fetched);
        if (FAILED(hr)) break;
        for (DWORD i = 0; i < fetched; i++) {
            PWSTR raw = ids[i];
            ids[i] = nullptr;
            if (raw == nullptr) continue;
            std::wstring childId(raw);
            CoTaskMemFree(raw);
            std::wstring childName;
            GUID contentType = GUID_NULL;
            if (!getObjectNameAndType(properties, childId, childName, contentType)) continue;
            if (_wcsicmp(childName.c_str(), name.c_str()) == 0
                && (wantContainer ? isContainer(contentType) : !isContainer(contentType))) {
                for (DWORD j = i + 1; j < fetched; j++) {
                    if (ids[j] != nullptr) CoTaskMemFree(ids[j]);
                }
                return childId;
            }
        }
        if (fetched == 0) break;
    }
    return L"";
}

std::wstring resolveDevicePath(IPortableDeviceContent* content,
                               IPortableDeviceProperties* properties,
                               const std::wstring& rootId, const std::wstring& path,
                               bool lastIsContainer) {
    std::vector<std::wstring> parts;
    size_t start = 0;
    while (start < path.size()) {
        while (start < path.size() && (path[start] == L'/' || path[start] == L'\\')) start++;
        if (start >= path.size()) break;
        size_t end = path.find_first_of(L"/\\", start);
        if (end == std::wstring::npos) end = path.size();
        parts.push_back(path.substr(start, end - start));
        start = end;
    }
    std::wstring current = rootId;
    for (size_t i = 0; i < parts.size(); i++) {
        bool wantContainer = (i + 1 < parts.size()) || lastIsContainer;
        current = findChildObject(content, properties, current, parts[i], wantContainer);
        if (current.empty()) return L"";
    }
    return current;
}

std::wstring resolveDocsFolder(IPortableDeviceContent* content,
                               IPortableDeviceProperties* properties,
                               const std::wstring& docsId,
                               const std::wstring& folderPath) {
    std::wstring lower = lowerOf(folderPath);
    static const std::wstring prefix = L"/documents";
    if (lower.compare(0, prefix.size(), prefix) != 0) return L"";
    if (lower.size() > prefix.size() && lower[prefix.size()] != L'/') return L"";
    std::wstring rest = folderPath.substr(prefix.size());
    if (rest.empty() || rest == L"/") return docsId;
    return resolveDevicePath(content, properties, docsId, rest, true);
}

std::wstring getParentId(IPortableDeviceProperties* properties,
                         const std::wstring& objectId) {
    ComPtr<IPortableDeviceValues> values;
    HRESULT hr = properties->GetValues(objectId.c_str(), nullptr, values.GetAddressOf());
    if (FAILED(hr) || !values) return L"";
    PWSTR raw = nullptr;
    std::wstring result;
    if (SUCCEEDED(values->GetStringValue(WPD_OBJECT_PARENT_ID, &raw)) && raw != nullptr) {
        result = raw;
        CoTaskMemFree(raw);
    }
    return result;
}

bool folderIsEmpty(IPortableDeviceContent* content, const std::wstring& folderId) {
    ComPtr<IEnumPortableDeviceObjectIDs> enumerator;
    HRESULT hr = content->EnumObjects(0, folderId.c_str(), nullptr, enumerator.GetAddressOf());
    if (FAILED(hr) || !enumerator) return false;
    PWSTR ids[1] = {nullptr};
    DWORD fetched = 0;
    hr = enumerator->Next(1, ids, &fetched);
    if (FAILED(hr)) return false;
    for (DWORD i = 0; i < fetched; i++) {
        if (ids[i] != nullptr) CoTaskMemFree(ids[i]);
    }
    return fetched == 0;
}

bool deleteFolderTree(IPortableDeviceContent* content,
                      IPortableDeviceProperties* properties,
                      const std::wstring& folderId) {
    std::vector<std::pair<std::wstring, bool>> children;
    ComPtr<IEnumPortableDeviceObjectIDs> enumerator;
    HRESULT hr = content->EnumObjects(0, folderId.c_str(), nullptr, enumerator.GetAddressOf());
    if (FAILED(hr) || !enumerator) return false;
    while (hr == S_OK) {
        PWSTR ids[16] = {nullptr};
        DWORD fetched = 0;
        hr = enumerator->Next(16, ids, &fetched);
        if (FAILED(hr)) break;
        for (DWORD i = 0; i < fetched; i++) {
            PWSTR raw = ids[i];
            ids[i] = nullptr;
            if (raw == nullptr) continue;
            std::wstring childId(raw);
            CoTaskMemFree(raw);
            std::wstring childName;
            GUID contentType = GUID_NULL;
            if (!getObjectNameAndType(properties, childId, childName, contentType)) continue;
            children.push_back({childId, isContainer(contentType)});
        }
        if (fetched == 0) break;
    }
    for (const auto& child : children) {
        if (child.second) {
            deleteFolderTree(content, properties, child.first);
        } else {
            deleteWpdObject(content, child.first);
        }
    }
    return SUCCEEDED(deleteWpdObject(content, folderId));
}

bool readWpdText(IPortableDeviceContent* content, const std::wstring& objectId,
                 std::wstring& out) {
    out.clear();
    ComPtr<IPortableDeviceResources> resources;
    HRESULT hr = content->Transfer(resources.GetAddressOf());
    if (FAILED(hr) || !resources) return false;
    ComPtr<IStream> stream;
    DWORD optimal = 0;
    hr = resources->GetStream(objectId.c_str(), WPD_RESOURCE_DEFAULT, STGM_READ,
                              &optimal, stream.GetAddressOf());
    if (FAILED(hr) || !stream) return false;
    std::string bytes;
    char buffer[256];
    while (bytes.size() < 512) {
        ULONG read = 0;
        ULONG want = (ULONG)std::min<size_t>(sizeof(buffer), 512 - bytes.size());
        hr = stream->Read(buffer, want, &read);
        if (FAILED(hr) || read == 0) break;
        bytes.append(buffer, read);
    }
    out = fromUtf8(bytes);
    return true;
}

std::wstring trimOf(const std::wstring& text) {
    size_t start = 0;
    size_t end = text.size();
    auto space = [](wchar_t ch) {
        return ch == L' ' || ch == L'\t' || ch == L'\r' || ch == L'\n';
    };
    while (start < end && space(text[start])) start++;
    while (end > start && space(text[end - 1])) end--;
    return text.substr(start, end - start);
}

bool safeThumbnailName(const std::wstring& name) {
    if (name.empty() || name.size() > 255) return false;
    if (name.find_first_of(L"/\\") != std::wstring::npos) return false;
    return name != L"." && name != L"..";
}

void cleanupWpdThumbnail(IPortableDeviceContent* content,
                         IPortableDeviceProperties* properties,
                         const std::wstring& coverIndex) {
    if (coverIndex.empty()) return;
    std::wstring indexId = resolveDevicePath(
        content, properties, WPD_DEVICE_OBJECT_ID, coverIndex, false);
    if (indexId.empty()) return;
    std::wstring text;
    if (!readWpdText(content, indexId, text)) return;
    std::wstring tfname = trimOf(text);
    if (!safeThumbnailName(tfname)) return;
    std::wstring thumbId = resolveDevicePath(
        content, properties, WPD_DEVICE_OBJECT_ID,
        L"/system/thumbnails/" + tfname, false);
    if (!thumbId.empty()) deleteWpdObject(content, thumbId);
    std::wstring cacheId = resolveDevicePath(
        content, properties, WPD_DEVICE_OBJECT_ID,
        L"/amazon-cover-bug/" + tfname, false);
    if (!cacheId.empty()) deleteWpdObject(content, cacheId);
    deleteWpdObject(content, indexId);
}

void cleanupWpdSidecar(IPortableDeviceContent* content,
                       IPortableDeviceProperties* properties,
                       const std::wstring& docsId,
                       const std::vector<DocFile>& remaining,
                       const DocFile& book, const std::wstring& folderPath) {
    std::wstring stem = stemOf(book.name);
    std::wstring parentId = resolveDocsFolder(content, properties, docsId, folderPath);
    if (parentId.empty()) return;
    bool shared = false;
    for (const auto& other : remaining) {
        if (other.id == book.id) continue;
        if (_wcsicmp(other.folder.c_str(), book.folder.c_str()) != 0) continue;
        if (!isEbookName(other.name)) continue;
        if (_wcsicmp(stemOf(other.name).c_str(), stem.c_str()) == 0) {
            shared = true;
            break;
        }
    }
    if (shared) return;
    std::wstring sidecarId = findChildObject(
        content, properties, parentId, stem + L".sdr", true);
    if (!sidecarId.empty()) deleteFolderTree(content, properties, sidecarId);
}

void pruneWpdParents(IPortableDeviceContent* content,
                     IPortableDeviceProperties* properties,
                     const std::wstring& docsId, const std::wstring& folderPath) {
    std::wstring id = resolveDocsFolder(content, properties, docsId, folderPath);
    while (!id.empty() && id != docsId) {
        if (!folderIsEmpty(content, id)) break;
        std::wstring parent = getParentId(properties, id);
        if (FAILED(deleteWpdObject(content, id))) break;
        id = parent;
    }
}

int cmdRemove() {
    std::string raw = readAllStdin();
    std::vector<RemoveTarget> targets;
    size_t start = 0;
    while (start < raw.size()) {
        size_t end = raw.find('\n', start);
        if (end == std::string::npos) end = raw.size();
        std::string line = raw.substr(start, end - start);
        start = end + 1;
        if (!line.empty() && line.back() == '\r') line.pop_back();
        if (line.empty()) continue;
        size_t tab1 = line.find('\t');
        if (tab1 == std::string::npos) continue;
        size_t tab2 = line.find('\t', tab1 + 1);
        if (tab2 == std::string::npos) continue;
        std::string folderPart = line.substr(tab2 + 1);
        std::string coverPart;
        size_t tab3 = folderPart.find('\t');
        if (tab3 != std::string::npos) {
            coverPart = folderPart.substr(tab3 + 1);
            folderPart = folderPart.substr(0, tab3);
        }
        RemoveTarget target;
        target.id = fromUtf8(percentDecode(line.substr(0, tab1)));
        target.name = fromUtf8(percentDecode(line.substr(tab1 + 1, tab2 - tab1 - 1)));
        target.folder = fromUtf8(percentDecode(folderPart));
        target.coverIndex = fromUtf8(percentDecode(coverPart));
        targets.push_back(target);
    }
    if (targets.empty()) return 0;

    std::vector<DeviceInfo> devices;
    HRESULT hr = listKindles(devices);
    if (FAILED(hr) || devices.empty()) {
        if (FAILED(hr)) printHr(L"kindlemtp: failed to enumerate portable devices", hr);
        else errLine(L"kindlemtp: no Kindle devices found");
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
    std::wstring docsId;
    if (!findDocsRoot(content.Get(), properties.Get(), docsId)) {
        errLine(L"kindlemtp: documents folder not found");
        return 1;
    }
    std::vector<DocFile> files;
    if (!collectDocs(content.Get(), properties.Get(), docsId, L"/documents", 8, files)) {
        errLine(L"kindlemtp: failed to enumerate documents");
        return 1;
    }
    std::unordered_map<std::wstring, size_t> byId;
    for (size_t i = 0; i < files.size(); i++) byId[files[i].id] = i;

    std::vector<const wchar_t*> statuses(targets.size(), L"failed");
    for (size_t index = 0; index < targets.size(); index++) {
        const auto& target = targets[index];
        const wchar_t* status = L"failed";
        auto found = byId.find(target.id);
        if (found == byId.end()) {
            status = L"not_found";
        } else {
            const DocFile& file = files[found->second];
            if (file.name != target.name || file.folder != target.folder) {
                status = L"mismatch";
            } else {
                hr = deleteWpdObject(content.Get(), file.id);
                if (SUCCEEDED(hr)) status = L"deleted";
                else status = L"delete_error";
            }
        }
        statuses[index] = status;
    }

    bool uncertain = false;
    for (const wchar_t* status : statuses) {
        if (_wcsicmp(status, L"delete_error") == 0) {
            uncertain = true;
            break;
        }
    }
    if (uncertain) {
        std::vector<DocFile> checkFiles;
        if (collectDocs(content.Get(), properties.Get(), docsId, L"/documents", 8, checkFiles)) {
            std::unordered_map<std::wstring, size_t> checkById;
            for (size_t i = 0; i < checkFiles.size(); i++) checkById[checkFiles[i].id] = i;
            for (size_t i = 0; i < targets.size(); i++) {
                if (_wcsicmp(statuses[i], L"delete_error") != 0) continue;
                statuses[i] = checkById.find(targets[i].id) == checkById.end() ? L"deleted" : L"failed";
            }
        }
    }

    bool anyDeleted = false;
    for (const wchar_t* status : statuses) {
        if (_wcsicmp(status, L"deleted") == 0) {
            anyDeleted = true;
            break;
        }
    }
    if (anyDeleted) {
        // 书文件全部删掉后再列一次，按剩余文件判断共享的 .sdr 是否仍需保留。
        std::vector<DocFile> remaining;
        bool remainingOk = collectDocs(
            content.Get(), properties.Get(), docsId, L"/documents", 8, remaining);
        for (size_t i = 0; i < targets.size(); i++) {
            if (_wcsicmp(statuses[i], L"deleted") != 0) continue;
            auto found = byId.find(targets[i].id);
            if (found == byId.end()) continue;
            const DocFile& book = files[found->second];
            if (remainingOk) {
                cleanupWpdSidecar(
                    content.Get(), properties.Get(), docsId, remaining, book, book.folder);
            }
            cleanupWpdThumbnail(content.Get(), properties.Get(), targets[i].coverIndex);
            pruneWpdParents(content.Get(), properties.Get(), docsId, book.folder);
        }
    }

    for (size_t i = 0; i < statuses.size(); i++) {
        const wchar_t* status = _wcsicmp(statuses[i], L"delete_error") == 0
            ? L"failed" : statuses[i];
        outLine(status);
    }
    // 先输出无前缀状态，兼容仍在运行的旧 sidecar；带序号的标记行供新版本解析。
    for (size_t i = 0; i < statuses.size(); i++) {
        const wchar_t* status = _wcsicmp(statuses[i], L"delete_error") == 0
            ? L"failed" : statuses[i];
        outLine(L"__kindlemtp_remove__\t" + std::to_wstring(i) + L"\t" + status);
    }
    return 0;
}

void usage() {
    errLine(
        L"usage:\n"
        L"  kindlemtp detect\n"
        L"  kindlemtp send <local file> <remote folder, e.g. /documents>\n"
        L"  kindlemtp library\n"
        L"  kindlemtp remove            (targets on stdin)");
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
    } else if (argc >= 2 && _wcsicmp(argv[1], L"library") == 0) {
        code = cmdLibrary();
    } else if (argc >= 2 && _wcsicmp(argv[1], L"remove") == 0) {
        code = cmdRemove();
    } else {
        usage();
    }

    CoUninitialize();
    return code;
}
