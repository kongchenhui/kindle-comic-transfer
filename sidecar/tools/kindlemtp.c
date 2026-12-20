/*
 * kindlemtp —— libmtp 的薄封装，只为清掉一个设备标志。
 *
 * 背景：libmtp 把 Amazon VID 1949 / PID 9981（Paperwhite Signature）认成
 * "Kindle Scribe 32GB"，并套上 DEVICE_FLAGS_ANDROID_BUGS，里面含
 * FORCE_RESET_ON_CLOSE。libmtp 在 close_usb() 里看到这个标志就会
 * libusb_reset_device()——每次命令行工具退出都复位一次 USB，Kindle 因此
 * 退出「连接页面」并从 USB 总线消失，必须重新插拔。
 *
 * 这里在打开设备前把该标志清掉，关闭时就不复位。其余行为与 mtp-sendfile
 * 一致：第二个参数是目标文件夹的绝对路径（文件名取自本地路径的 basename）。
 *
 * 用法：
 *   kindlemtp send <本地文件> <远程文件夹绝对路径>   例如 /documents
 *   kindlemtp list                                  列出设备上的文件
 */
#include <libmtp.h>
#include <libgen.h>
#include <ctype.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#include <sys/stat.h>
#include <unistd.h>

#define FLAG_FORCE_RESET_ON_CLOSE 0x10000000u

static LIBMTP_mtpdevice_t *open_kindle(void) {
    LIBMTP_raw_device_t *raw = NULL;
    int n = 0;
    LIBMTP_error_number_t err = LIBMTP_Detect_Raw_Devices(&raw, &n);
    if (err != LIBMTP_ERROR_NONE || raw == NULL || n <= 0) {
        fprintf(stderr, "kindlemtp: no devices found\n");
        free(raw);
        return NULL;
    }

    int pick = -1;
    for (int i = 0; i < n; i++) {
        if (raw[i].device_entry.vendor_id == 0x1949) {
            pick = i;
            break;
        }
    }
    if (pick < 0) pick = 0;

    /* 关键：不要复位 USB。标志在 raw device 上，library 打开时会拷进去。 */
    raw[pick].device_entry.device_flags &= ~FLAG_FORCE_RESET_ON_CLOSE;

    /* 必须用 cached 版本：flush_handles() 开头是 if (!device->cached) return;
       用 Uncached 打开时对象句柄列表永远不加载，文件列表恒为 0，目录树也就
       建不出来（表现为 parent folder not found）。 */
    LIBMTP_mtpdevice_t *dev = LIBMTP_Open_Raw_Device(&raw[pick]);
    free(raw);
    if (dev == NULL) {
        fprintf(stderr, "kindlemtp: failed to open device\n");
        return NULL;
    }
    return dev;
}

/* 路径 -> folder_id（抄 libmtp examples/pathutils.c 的查找，只做绝对路径） */
static uint32_t lookup_folder_id(LIBMTP_folder_t *folder, const char *path,
                                 const char *parent) {
    if (strcmp(path, "/") == 0) return 0;
    if (folder == NULL) return (uint32_t)-1;

    size_t len = strlen(parent) + strlen(folder->name) + 2;
    char *current = malloc(len);
    if (current == NULL) return (uint32_t)-1;
    snprintf(current, len, "%s/%s", parent, folder->name);

    if (strcasecmp(path, current) == 0) {
        uint32_t id = folder->folder_id;
        free(current);
        return id;
    }

    uint32_t ret = (uint32_t)-1;
    if (strncasecmp(path, current, strlen(current)) == 0) {
        ret = lookup_folder_id(folder->child, path, current);
    }
    free(current);
    if (ret != (uint32_t)-1) return ret;
    return lookup_folder_id(folder->sibling, path, parent);
}

/* 传输进度：只在百分比变化时打印一行，供上层解析 */
static uint64_t progress_last = (uint64_t)-1;

static int send_progress(uint64_t const sent, uint64_t const total,
                         void const * const data) {
    (void)data;
    if (total == 0) return 0;
    int percent = (int)((sent * 100) / total);
    if (percent != (int)progress_last) {
        progress_last = (uint64_t)percent;
        printf("Progress: %llu of %llu (%d%%)\n",
               (unsigned long long)sent, (unsigned long long)total, percent);
        fflush(stdout);
    }
    return 0;
}

static int cmd_send(const char *local, const char *remote_folder) {
    struct stat sb;
    if (stat(local, &sb) != 0) {
        perror(local);
        return 1;
    }

    LIBMTP_mtpdevice_t *dev = open_kindle();
    if (dev == NULL) return 1;

    /* 设备刚插上或刚退出过会话时，对象句柄列表可能暂时为空——重试几次。
       每次重试前先取一次文件列表（libmtp 借此刷新对象缓存），否则
       LIBMTP_Get_Folder_List 也会是空。 */
    uint32_t parent_id = (uint32_t)-1;
    for (int attempt = 0; attempt < 4 && parent_id == (uint32_t)-1; attempt++) {
        if (attempt > 0) sleep(1);
        LIBMTP_file_t *probe_files = LIBMTP_Get_Filelisting_With_Callback(dev, NULL, NULL);
        int nfiles = 0;
        for (LIBMTP_file_t *pf = probe_files; pf != NULL; pf = pf->next) nfiles++;
        LIBMTP_destroy_file_t(probe_files);

        LIBMTP_folder_t *folders = LIBMTP_Get_Folder_List(dev);
        if (folders != NULL) {
            parent_id = lookup_folder_id(folders, remote_folder, "");
            LIBMTP_destroy_folder_t(folders);
        }
        if (parent_id == (uint32_t)-1) {
            fprintf(stderr,
                    "kindlemtp: attempt %d: files=%d, folder %s not found yet\n",
                    attempt + 1, nfiles, remote_folder);
        }
    }
    if (parent_id == (uint32_t)-1) {
        fprintf(stderr,
                "kindlemtp: parent folder not found: %s "
                "(设备返回的对象列表为空或没有该目录；"
                "请确认 Kindle 屏幕停在「连接页面」并重试)\n",
                remote_folder);
        LIBMTP_Release_Device(dev);
        return 1;
    }

    char *name_copy = strdup(local);
    if (name_copy == NULL) {
        LIBMTP_Release_Device(dev);
        return 1;
    }
    const char *filename = basename(name_copy);

    LIBMTP_file_t *file = LIBMTP_new_file_t();
    if (file == NULL) {
        free(name_copy);
        LIBMTP_Release_Device(dev);
        return 1;
    }
    file->filesize = (uint64_t)sb.st_size;
    file->filename = strdup(filename);
    file->filetype = LIBMTP_FILETYPE_UNKNOWN;
    file->parent_id = parent_id;
    file->storage_id = 0;

    progress_last = (uint64_t)-1;
    int rc = LIBMTP_Send_File_From_File(dev, local, file, send_progress, NULL);
    if (rc != 0) {
        printf("Error sending file.\n");
        LIBMTP_Dump_Errorstack(dev);
        LIBMTP_Clear_Errorstack(dev);
    } else {
        printf("New file ID: %u\n", file->item_id);
    }

    LIBMTP_destroy_file_t(file);
    free(name_copy);
    LIBMTP_Release_Device(dev);
    return rc == 0 ? 0 : 1;
}

static void dump_folders(LIBMTP_folder_t *folder, int level) {
    for (; folder != NULL; folder = folder->sibling) {
        printf("%u\t%u\t", folder->folder_id, folder->parent_id);
        for (int i = 0; i < level; i++) printf("  ");
        printf("%s\n", folder->name);
        dump_folders(folder->child, level + 1);
    }
}

static int cmd_folders(void) {
    LIBMTP_mtpdevice_t *dev = open_kindle();
    if (dev == NULL) return 1;

    /* 先取一次文件列表填充 libmtp 的对象缓存，folder 列表是从中推导的 */
    LIBMTP_file_t *files = LIBMTP_Get_Filelisting_With_Callback(dev, NULL, NULL);
    int nfiles = 0;
    for (LIBMTP_file_t *f = files; f != NULL; f = f->next) nfiles++;
    fprintf(stderr, "kindlemtp: files=%d\n", nfiles);
    LIBMTP_destroy_file_t(files);

    LIBMTP_folder_t *folders = LIBMTP_Get_Folder_List(dev);
    if (folders == NULL) {
        fprintf(stderr, "kindlemtp: folder list is NULL\n");
        LIBMTP_Dump_Errorstack(dev);
        LIBMTP_Release_Device(dev);
        return 1;
    }
    dump_folders(folders, 0);
    LIBMTP_destroy_folder_t(folders);
    LIBMTP_Release_Device(dev);
    return 0;
}


static int delete_recursive(LIBMTP_mtpdevice_t *dev, LIBMTP_file_t *files,
                            LIBMTP_folder_t *folders, uint32_t id) {
    /* 先删文件 */
    for (LIBMTP_file_t *f = files; f != NULL; f = f->next) {
        if (f->parent_id == id && f->item_id != id) {
            LIBMTP_Delete_Object(dev, f->item_id);
        }
    }
    /* 再删子目录（先递归删空） */
    for (LIBMTP_folder_t *d = folders; d != NULL; d = d->sibling) {
        if (d->parent_id == id && d->folder_id != id) {
            delete_recursive(dev, files, d->child, d->folder_id);
            LIBMTP_Delete_Object(dev, d->folder_id);
        }
    }
    return LIBMTP_Delete_Object(dev, id);
}

static int cmd_rm(const char *id_str, int recursive) {
    uint32_t id = (uint32_t)strtoul(id_str, NULL, 10);
    if (id == 0) {
        fprintf(stderr, "kindlemtp: invalid id: %s\n", id_str);
        return 1;
    }

    LIBMTP_mtpdevice_t *dev = open_kindle();
    if (dev == NULL) return 1;

    LIBMTP_file_t *files = LIBMTP_Get_Filelisting_With_Callback(dev, NULL, NULL);
    int rc;
    if (recursive) {
        LIBMTP_folder_t *folders = LIBMTP_Get_Folder_List(dev);
        rc = delete_recursive(dev, files, folders, id);
        if (folders != NULL) LIBMTP_destroy_folder_t(folders);
    } else {
        rc = LIBMTP_Delete_Object(dev, id);
    }
    LIBMTP_destroy_file_t(files);
    LIBMTP_Release_Device(dev);

    if (rc != 0) {
        fprintf(stderr, "kindlemtp: delete failed for %u\n", id);
        return 1;
    }
    printf("deleted %u\n", id);
    return 0;
}

static int cmd_get(const char *id_str, const char *out) {
    uint32_t id = (uint32_t)strtoul(id_str, NULL, 10);
    if (id == 0) {
        fprintf(stderr, "kindlemtp: invalid id: %s\n", id_str);
        return 1;
    }
    LIBMTP_mtpdevice_t *dev = open_kindle();
    if (dev == NULL) return 1;
    int rc = LIBMTP_Get_File_To_File(dev, id, out, NULL, NULL);
    LIBMTP_Release_Device(dev);
    if (rc != 0) {
        fprintf(stderr, "kindlemtp: failed to get file %u\n", id);
        return 1;
    }
    printf("saved %s\n", out);
    return 0;
}

static int cmd_list(void) {
    LIBMTP_mtpdevice_t *dev = open_kindle();
    if (dev == NULL) return 1;

    LIBMTP_file_t *files = LIBMTP_Get_Filelisting_With_Callback(dev, NULL, NULL);
    for (LIBMTP_file_t *f = files; f != NULL; f = f->next) {
        printf("%u\t%u\t%llu\t%s\n", f->item_id, f->parent_id,
               (unsigned long long)f->filesize, f->filename);
    }
    LIBMTP_destroy_file_t(files);
    LIBMTP_Release_Device(dev);
    return 0;
}

/* ------------------------------------------------------------------ */
/* 设备书籍：library 输出 JSON，remove 从 stdin 读取删除目标             */
/* ------------------------------------------------------------------ */

static void json_string(const char *text) {
    putchar('"');
    for (const unsigned char *p = (const unsigned char *)(text ? text : ""); *p; p++) {
        switch (*p) {
            case '"': fputs("\\\"", stdout); break;
            case '\\': fputs("\\\\", stdout); break;
            case '\b': fputs("\\b", stdout); break;
            case '\f': fputs("\\f", stdout); break;
            case '\n': fputs("\\n", stdout); break;
            case '\r': fputs("\\r", stdout); break;
            case '\t': fputs("\\t", stdout); break;
            default:
                if (*p < 0x20) {
                    printf("\\u%04x", (unsigned int)*p);
                } else {
                    putchar(*p);
                }
        }
    }
    putchar('"');
}

typedef struct {
    uint32_t id;
    char *path;
} FolderPath;

typedef struct {
    FolderPath *items;
    size_t length;
    size_t capacity;
} FolderPaths;

static void folder_paths_add(FolderPaths *paths, uint32_t id, const char *path) {
    if (paths->length == paths->capacity) {
        size_t next = paths->capacity == 0 ? 16 : paths->capacity * 2;
        FolderPath *grown = realloc(paths->items, next * sizeof(FolderPath));
        if (grown == NULL) return;
        paths->items = grown;
        paths->capacity = next;
    }
    char *copy = strdup(path);
    if (copy == NULL) return;
    paths->items[paths->length].id = id;
    paths->items[paths->length].path = copy;
    paths->length++;
}

static void collect_folder_paths(LIBMTP_folder_t *folder, const char *parent, FolderPaths *paths) {
    for (; folder != NULL; folder = folder->sibling) {
        size_t length = strlen(parent) + strlen(folder->name) + 2;
        char *path = malloc(length);
        if (path == NULL) return;
        snprintf(path, length, "%s/%s", parent, folder->name);
        folder_paths_add(paths, folder->folder_id, path);
        collect_folder_paths(folder->child, path, paths);
        free(path);
    }
}

static const char *folder_path_for(const FolderPaths *paths, uint32_t id) {
    for (size_t i = 0; i < paths->length; i++) {
        if (paths->items[i].id == id) return paths->items[i].path;
    }
    return NULL;
}

static int is_folder_id(const FolderPaths *paths, uint32_t id) {
    for (size_t i = 0; i < paths->length; i++) {
        if (paths->items[i].id == id) return 1;
    }
    return 0;
}

static void folder_paths_free(FolderPaths *paths) {
    for (size_t i = 0; i < paths->length; i++) free(paths->items[i].path);
    free(paths->items);
}

static int is_documents_path(const char *path) {
    static const char prefix[] = "/documents";
    size_t length = sizeof(prefix) - 1;
    if (strncasecmp(path, prefix, length) != 0) return 0;
    return path[length] == '\0' || path[length] == '/';
}

static int cmd_library(void) {
    LIBMTP_mtpdevice_t *dev = open_kindle();
    if (dev == NULL) return 1;

    LIBMTP_file_t *files = LIBMTP_Get_Filelisting_With_Callback(dev, NULL, NULL);
    if (files == NULL) {
        fprintf(stderr, "kindlemtp: file listing failed\n");
        LIBMTP_Release_Device(dev);
        return 1;
    }
    LIBMTP_folder_t *folders = LIBMTP_Get_Folder_List(dev);
    if (folders == NULL) {
        fprintf(stderr, "kindlemtp: folder list is NULL\n");
        LIBMTP_destroy_file_t(files);
        LIBMTP_Release_Device(dev);
        return 1;
    }

    FolderPaths paths = {0};
    collect_folder_paths(folders, "", &paths);
    if (paths.length == 0) {
        fprintf(stderr, "kindlemtp: no folders\n");
        LIBMTP_destroy_folder_t(folders);
        LIBMTP_destroy_file_t(files);
        LIBMTP_Release_Device(dev);
        return 1;
    }

    int has_documents = 0;
    for (size_t i = 0; i < paths.length; i++) {
        if (is_documents_path(paths.items[i].path)) {
            has_documents = 1;
            break;
        }
    }
    if (!has_documents) {
        fprintf(stderr, "kindlemtp: documents folder not found\n");
        folder_paths_free(&paths);
        LIBMTP_destroy_folder_t(folders);
        LIBMTP_destroy_file_t(files);
        LIBMTP_Release_Device(dev);
        return 1;
    }

    fputs("{\"files\":[", stdout);
    int first = 1;
    for (LIBMTP_file_t *f = files; f != NULL; f = f->next) {
        if (f->filename == NULL || is_folder_id(&paths, f->item_id)) continue;
        const char *folder = folder_path_for(&paths, f->parent_id);
        if (folder == NULL || !is_documents_path(folder)) continue;
        if (!first) putchar(',');
        first = 0;
        fputs("{\"id\":", stdout);
        char id_text[32];
        snprintf(id_text, sizeof(id_text), "%u", f->item_id);
        json_string(id_text);
        fputs(",\"name\":", stdout);
        json_string(f->filename);
        fputs(",\"folder\":", stdout);
        json_string(folder);
        printf(",\"size\":%llu,\"modified\":%llu}",
               (unsigned long long)f->filesize,
               (unsigned long long)(f->modificationdate > 0 ? f->modificationdate : 0));
    }
    fputs("]}\n", stdout);

    folder_paths_free(&paths);
    LIBMTP_destroy_folder_t(folders);
    LIBMTP_destroy_file_t(files);
    LIBMTP_Release_Device(dev);
    return 0;
}

static int hex_value(char ch) {
    if (ch >= '0' && ch <= '9') return ch - '0';
    if (ch >= 'a' && ch <= 'f') return ch - 'a' + 10;
    if (ch >= 'A' && ch <= 'F') return ch - 'A' + 10;
    return -1;
}

static char *url_decode(const char *text) {
    size_t length = strlen(text);
    char *out = malloc(length + 1);
    if (out == NULL) return NULL;
    size_t j = 0;
    for (size_t i = 0; i < length; i++) {
        if (text[i] == '%' && i + 2 < length) {
            int high = hex_value(text[i + 1]);
            int low = hex_value(text[i + 2]);
            if (high >= 0 && low >= 0) {
                out[j++] = (char)((high << 4) | low);
                i += 2;
                continue;
            }
        }
        out[j++] = text[i];
    }
    out[j] = '\0';
    return out;
}

typedef struct {
    char *id;
    char *name;
    char *folder;
    char *cover_index;
} RemoveTarget;

static int has_book_extension(const char *name) {
    static const char *exts[] = {
        ".kfx", ".azw3", ".azw", ".mobi", ".prc", ".pdf",
        ".epub", ".txt", ".azw1", ".tpz", ".azw4", ".pobi", NULL,
    };
    if (name == NULL) return 0;
    const char *dot = strrchr(name, '.');
    if (dot == NULL || dot == name) return 0;
    for (int i = 0; exts[i] != NULL; i++) {
        if (strcasecmp(dot, exts[i]) == 0) return 1;
    }
    return 0;
}

static char *book_stem(const char *name) {
    char *copy = strdup(name != NULL ? name : "");
    if (copy == NULL) return NULL;
    char *dot = strrchr(copy, '.');
    if (dot != NULL && dot != copy) *dot = '\0';
    return copy;
}

static LIBMTP_folder_t *find_folder_node(LIBMTP_folder_t *folder, uint32_t id) {
    for (; folder != NULL; folder = folder->sibling) {
        if (folder->folder_id == id) return folder;
        LIBMTP_folder_t *found = find_folder_node(folder->child, id);
        if (found != NULL) return found;
    }
    return NULL;
}

static void delete_folder_tree(LIBMTP_mtpdevice_t *dev, LIBMTP_file_t *files,
                               LIBMTP_folder_t *folder) {
    if (folder == NULL) return;
    for (LIBMTP_file_t *f = files; f != NULL; f = f->next) {
        if (f->parent_id == folder->folder_id && f->item_id != folder->folder_id) {
            LIBMTP_Delete_Object(dev, f->item_id);
        }
    }
    for (LIBMTP_folder_t *child = folder->child; child != NULL; child = child->sibling) {
        delete_folder_tree(dev, files, child);
    }
    LIBMTP_Delete_Object(dev, folder->folder_id);
}

static int id_in_list(uint32_t id, const uint32_t *ids, size_t count) {
    for (size_t i = 0; i < count; i++) {
        if (ids[i] == id) return 1;
    }
    return 0;
}

static int folder_has_child(LIBMTP_folder_t *folder, uint32_t parent_id,
                            const uint32_t *deleted, size_t deleted_count) {
    for (; folder != NULL; folder = folder->sibling) {
        if (folder->parent_id == parent_id
            && !id_in_list(folder->folder_id, deleted, deleted_count)) {
            return 1;
        }
        if (folder_has_child(folder->child, parent_id, deleted, deleted_count)) return 1;
    }
    return 0;
}

static int folder_is_empty(LIBMTP_file_t *files, LIBMTP_folder_t *folders,
                           uint32_t id, const uint32_t *deleted,
                           size_t deleted_count) {
    for (LIBMTP_file_t *f = files; f != NULL; f = f->next) {
        if (f->parent_id == id) return 0;
    }
    return !folder_has_child(folders, id, deleted, deleted_count);
}

static LIBMTP_file_t *find_file_at_path(LIBMTP_file_t *files,
                                        const FolderPaths *paths,
                                        const char *path) {
    if (files == NULL || paths == NULL || path == NULL || path[0] != '/') return NULL;
    const char *slash = strrchr(path, '/');
    if (slash == NULL || slash[1] == '\0') return NULL;
    size_t folder_len = (size_t)(slash - path);
    if (folder_len == 0) folder_len = 1;
    char *folder = malloc(folder_len + 1);
    if (folder == NULL) return NULL;
    memcpy(folder, path, folder_len);
    folder[folder_len] = '\0';
    const char *name = slash + 1;
    uint32_t folder_id = (uint32_t)-1;
    if (strcmp(folder, "/") == 0) folder_id = 0;
    for (size_t i = 0; i < paths->length && folder_id == (uint32_t)-1; i++) {
        if (strcasecmp(paths->items[i].path, folder) == 0) {
            folder_id = paths->items[i].id;
        }
    }
    free(folder);
    if (folder_id == (uint32_t)-1) return NULL;
    for (LIBMTP_file_t *f = files; f != NULL; f = f->next) {
        if (f->parent_id == folder_id && f->filename != NULL
            && strcmp(f->filename, name) == 0) {
            return f;
        }
    }
    return NULL;
}

static char *read_device_text(LIBMTP_mtpdevice_t *dev, uint32_t item_id, size_t limit) {
    char template[] = "/tmp/kindlemtp-cover-XXXXXX";
    int fd = mkstemp(template);
    if (fd < 0) return NULL;
    char *text = NULL;
    if (LIBMTP_Get_File_To_File_Descriptor(dev, item_id, fd, NULL, NULL) == 0
        && lseek(fd, 0, SEEK_SET) >= 0) {
        text = calloc(limit + 1, 1);
        if (text != NULL) {
            ssize_t got = read(fd, text, limit);
            if (got < 0) {
                free(text);
                text = NULL;
            } else {
                text[got] = '\0';
            }
        }
    }
    close(fd);
    unlink(template);
    return text;
}

static void cleanup_cover_thumbnail(LIBMTP_mtpdevice_t *dev, LIBMTP_file_t *files,
                                    const FolderPaths *paths,
                                    const char *cover_index) {
    if (files == NULL || paths == NULL || cover_index == NULL || cover_index[0] == '\0') {
        return;
    }
    LIBMTP_file_t *index = find_file_at_path(files, paths, cover_index);
    if (index == NULL) return;
    char *raw = read_device_text(dev, index->item_id, 512);
    if (raw == NULL) return;
    char *start = raw;
    while (*start != '\0' && isspace((unsigned char)*start)) start++;
    char *end = start + strlen(start);
    while (end > start && isspace((unsigned char)end[-1])) *--end = '\0';
    size_t length = strlen(start);
    if (length > 0 && length < 250
        && strchr(start, '/') == NULL && strchr(start, '\\') == NULL
        && strcmp(start, ".") != 0 && strcmp(start, "..") != 0) {
        char path[512];
        snprintf(path, sizeof(path), "/system/thumbnails/%s", start);
        LIBMTP_file_t *thumb = find_file_at_path(files, paths, path);
        if (thumb != NULL) LIBMTP_Delete_Object(dev, thumb->item_id);
        snprintf(path, sizeof(path), "/amazon-cover-bug/%s", start);
        LIBMTP_file_t *cache = find_file_at_path(files, paths, path);
        if (cache != NULL) LIBMTP_Delete_Object(dev, cache->item_id);
        LIBMTP_Delete_Object(dev, index->item_id);
    }
    free(raw);
}

static void cleanup_kindle_sidecar(LIBMTP_mtpdevice_t *dev, LIBMTP_file_t *files,
                                   LIBMTP_folder_t *folders, const FolderPaths *paths,
                                   const char *name, const char *folder,
                                   const char *cover_index) {
    if (files != NULL && folders != NULL && paths != NULL && name != NULL && folder != NULL) {
        char *stem = book_stem(name);
        if (stem != NULL) {
            uint32_t parent_id = (uint32_t)-1;
            for (size_t i = 0; i < paths->length; i++) {
                if (strcasecmp(paths->items[i].path, folder) == 0) {
                    parent_id = paths->items[i].id;
                    break;
                }
            }
            int shared = 0;
            if (parent_id != (uint32_t)-1) {
                for (LIBMTP_file_t *f = files; f != NULL; f = f->next) {
                    if (f->parent_id != parent_id || f->filename == NULL) continue;
                    if (strcmp(f->filename, name) == 0) continue;
                    if (!has_book_extension(f->filename)) continue;
                    char *other = book_stem(f->filename);
                    if (other != NULL && strcasecmp(other, stem) == 0) shared = 1;
                    free(other);
                    if (shared) break;
                }
            }
            if (!shared && parent_id != (uint32_t)-1) {
                size_t path_length = strlen(folder) + strlen(stem) + 8;
                char *sidecar_path = malloc(path_length);
                if (sidecar_path != NULL) {
                    snprintf(sidecar_path, path_length, "%s/%s.sdr", folder, stem);
                    uint32_t sidecar_id = lookup_folder_id(folders, sidecar_path, "");
                    if (sidecar_id != (uint32_t)-1) {
                        LIBMTP_folder_t *node = find_folder_node(folders, sidecar_id);
                        if (node != NULL) delete_folder_tree(dev, files, node);
                    }
                    free(sidecar_path);
                }
            }
            free(stem);
        }
    }
    cleanup_cover_thumbnail(dev, files, paths, cover_index);
}

static void prune_empty_folders(LIBMTP_mtpdevice_t *dev, LIBMTP_file_t *files,
                                LIBMTP_folder_t *folders, const FolderPaths *paths,
                                const char *folder, uint32_t docs_id,
                                uint32_t *deleted, size_t *deleted_count,
                                size_t capacity) {
    if (files == NULL || folders == NULL || paths == NULL || folder == NULL) return;
    uint32_t id = (uint32_t)-1;
    for (size_t i = 0; i < paths->length; i++) {
        if (strcasecmp(paths->items[i].path, folder) == 0) {
            id = paths->items[i].id;
            break;
        }
    }
    while (id != (uint32_t)-1 && id != docs_id && id != 0
           && !id_in_list(id, deleted, *deleted_count)) {
        if (!folder_is_empty(files, folders, id, deleted, *deleted_count)) break;
        LIBMTP_folder_t *node = find_folder_node(folders, id);
        uint32_t parent = node != NULL ? node->parent_id : (uint32_t)-1;
        if (LIBMTP_Delete_Object(dev, id) != 0) break;
        if (*deleted_count < capacity) deleted[(*deleted_count)++] = id;
        id = parent;
    }
}

static void free_remove_targets(RemoveTarget *targets, size_t count) {
    for (size_t i = 0; i < count; i++) {
        free(targets[i].id);
        free(targets[i].name);
        free(targets[i].folder);
        free(targets[i].cover_index);
    }
    free(targets);
}

static char *read_all_stdin(void) {
    size_t capacity = 4096;
    size_t length = 0;
    char *buffer = malloc(capacity);
    if (buffer == NULL) return NULL;
    for (;;) {
        if (length + 1 >= capacity) {
            size_t next = capacity * 2;
            char *grown = realloc(buffer, next);
            if (grown == NULL) {
                free(buffer);
                return NULL;
            }
            buffer = grown;
            capacity = next;
        }
        size_t got = fread(buffer + length, 1, capacity - length - 1, stdin);
        length += got;
        if (got == 0) break;
    }
    buffer[length] = '\0';
    return buffer;
}

static int cmd_remove(void) {
    char *input = read_all_stdin();
    if (input == NULL) {
        fprintf(stderr, "kindlemtp: failed to read targets\n");
        return 1;
    }

    RemoveTarget *targets = NULL;
    size_t target_count = 0;
    size_t target_capacity = 0;
    char *save = NULL;
    for (char *line = strtok_r(input, "\n", &save); line != NULL;
         line = strtok_r(NULL, "\n", &save)) {
        size_t line_length = strlen(line);
        if (line_length > 0 && line[line_length - 1] == '\r') line[line_length - 1] = '\0';
        if (line[0] == '\0') continue;
        char *first = line;
        char *tab1 = strchr(first, '\t');
        if (tab1 == NULL) continue;
        *tab1 = '\0';
        char *second = tab1 + 1;
        char *tab2 = strchr(second, '\t');
        if (tab2 == NULL) continue;
        *tab2 = '\0';
        char *third = tab2 + 1;
        char *fourth = NULL;
        char *tab3 = strchr(third, '\t');
        if (tab3 != NULL) {
            *tab3 = '\0';
            fourth = tab3 + 1;
        }
        if (target_count == target_capacity) {
            size_t next = target_capacity == 0 ? 16 : target_capacity * 2;
            RemoveTarget *grown = realloc(targets, next * sizeof(RemoveTarget));
            if (grown == NULL) break;
            targets = grown;
            target_capacity = next;
        }
        targets[target_count].id = url_decode(first);
        targets[target_count].name = url_decode(second);
        targets[target_count].folder = url_decode(third);
        targets[target_count].cover_index = url_decode(fourth != NULL ? fourth : "");
        target_count++;
    }

    if (target_count == 0) {
        free(targets);
        free(input);
        return 0;
    }

    LIBMTP_mtpdevice_t *dev = open_kindle();
    if (dev == NULL) {
        free_remove_targets(targets, target_count);
        free(input);
        return 1;
    }

    LIBMTP_file_t *files = LIBMTP_Get_Filelisting_With_Callback(dev, NULL, NULL);
    LIBMTP_folder_t *folders = LIBMTP_Get_Folder_List(dev);
    FolderPaths paths = {0};
    if (folders != NULL) collect_folder_paths(folders, "", &paths);
    const char **results = calloc(target_count, sizeof(const char *));
    if (results == NULL) {
        folder_paths_free(&paths);
        if (folders != NULL) LIBMTP_destroy_folder_t(folders);
        if (files != NULL) LIBMTP_destroy_file_t(files);
        LIBMTP_Release_Device(dev);
        free_remove_targets(targets, target_count);
        free(input);
        return 1;
    }

    for (size_t i = 0; i < target_count; i++) {
        const char *status = "failed";
        RemoveTarget *target = &targets[i];
        uint32_t wanted = (uint32_t)strtoul(target->id ? target->id : "", NULL, 10);
        if (wanted != 0 && files != NULL) {
            LIBMTP_file_t *found = NULL;
            for (LIBMTP_file_t *f = files; f != NULL; f = f->next) {
                if (f->item_id == wanted) {
                    found = f;
                    break;
                }
            }
            if (found == NULL) {
                status = "not_found";
            } else {
                const char *folder = folder_path_for(&paths, found->parent_id);
                int same_name = found->filename != NULL && target->name != NULL
                    && strcmp(found->filename, target->name) == 0;
                int same_folder = folder != NULL && target->folder != NULL
                    && strcmp(folder, target->folder) == 0;
                if (!same_name || !same_folder) {
                    status = "mismatch";
                } else if (LIBMTP_Delete_Object(dev, found->item_id) == 0) {
                    status = "deleted";
                } else {
                    // Kindle 有时删完对象仍返回错误；先记下，批量结束后在同一
                    // 会话里重新列一次文件确认，避免界面报失败但刷新后书已不见。
                    status = "delete_error";
                }
            }
        }
        results[i] = status;
    }

    int has_uncertain = 0;
    for (size_t i = 0; i < target_count; i++) {
        if (results[i] != NULL && strcmp(results[i], "delete_error") == 0) {
            has_uncertain = 1;
            break;
        }
    }
    if (has_uncertain) {
        LIBMTP_file_t *fresh = LIBMTP_Get_Filelisting_With_Callback(dev, NULL, NULL);
        if (fresh != NULL) {
            for (size_t i = 0; i < target_count; i++) {
                if (results[i] == NULL || strcmp(results[i], "delete_error") != 0) continue;
                uint32_t wanted = (uint32_t)strtoul(
                    targets[i].id ? targets[i].id : "", NULL, 10);
                int still_present = 0;
                for (LIBMTP_file_t *f = fresh; f != NULL; f = f->next) {
                    if (f->item_id == wanted) {
                        still_present = 1;
                        break;
                    }
                }
                results[i] = still_present ? "failed" : "deleted";
            }
            LIBMTP_destroy_file_t(fresh);
        }
    }

    int has_deleted = 0;
    for (size_t i = 0; i < target_count; i++) {
        if (results[i] != NULL && strcmp(results[i], "deleted") == 0) {
            has_deleted = 1;
            break;
        }
    }
    if (has_deleted) {
        // 书文件删完后再列一次，按剩余文件判断共享的 .sdr 是否仍需保留。
        LIBMTP_file_t *fresh_files = LIBMTP_Get_Filelisting_With_Callback(dev, NULL, NULL);
        LIBMTP_folder_t *fresh_folders = LIBMTP_Get_Folder_List(dev);
        FolderPaths fresh_paths = {0};
        if (fresh_folders != NULL) collect_folder_paths(fresh_folders, "", &fresh_paths);
        if (fresh_files != NULL && fresh_folders != NULL) {
            for (size_t i = 0; i < target_count; i++) {
                if (results[i] == NULL || strcmp(results[i], "deleted") != 0) continue;
                cleanup_kindle_sidecar(
                    dev, fresh_files, fresh_folders, &fresh_paths,
                    targets[i].name, targets[i].folder, targets[i].cover_index);
            }
        }
        if (fresh_folders != NULL) LIBMTP_destroy_folder_t(fresh_folders);
        if (fresh_files != NULL) LIBMTP_destroy_file_t(fresh_files);
        folder_paths_free(&fresh_paths);

        // 侧车和缩略图删掉后再列一次，清理已经变空的父目录。
        LIBMTP_file_t *prune_files = LIBMTP_Get_Filelisting_With_Callback(dev, NULL, NULL);
        LIBMTP_folder_t *prune_folders = LIBMTP_Get_Folder_List(dev);
        FolderPaths prune_paths = {0};
        if (prune_folders != NULL) collect_folder_paths(prune_folders, "", &prune_paths);
        if (prune_files != NULL && prune_folders != NULL) {
            uint32_t docs_id = lookup_folder_id(prune_folders, "/documents", "");
            size_t capacity = target_count * 16 + 16;
            uint32_t *pruned = calloc(capacity, sizeof(uint32_t));
            size_t pruned_count = 0;
            if (pruned != NULL) {
                for (size_t i = 0; i < target_count; i++) {
                    if (results[i] == NULL || strcmp(results[i], "deleted") != 0) continue;
                    prune_empty_folders(
                        dev, prune_files, prune_folders, &prune_paths,
                        targets[i].folder, docs_id, pruned, &pruned_count, capacity);
                }
                free(pruned);
            }
        }
        if (prune_folders != NULL) LIBMTP_destroy_folder_t(prune_folders);
        if (prune_files != NULL) LIBMTP_destroy_file_t(prune_files);
        folder_paths_free(&prune_paths);
    }

    for (size_t i = 0; i < target_count; i++) {
        const char *status = results[i] == NULL ? "failed" : results[i];
        if (strcmp(status, "delete_error") == 0) status = "failed";
        puts(status);
    }
    // 新调用方按带序号的标记行解析；先输出无前缀状态，兼容仍在前台运行的
    // 旧 sidecar（它只按顺序读取前 N 行）。
    for (size_t i = 0; i < target_count; i++) {
        const char *status = results[i] == NULL ? "failed" : results[i];
        if (strcmp(status, "delete_error") == 0) status = "failed";
        printf("__kindlemtp_remove__\t%zu\t%s\n", i, status);
    }
    fflush(stdout);

    free(results);
    folder_paths_free(&paths);
    if (folders != NULL) LIBMTP_destroy_folder_t(folders);
    if (files != NULL) LIBMTP_destroy_file_t(files);
    LIBMTP_Release_Device(dev);
    free_remove_targets(targets, target_count);
    free(input);
    return 0;
}

int main(int argc, char **argv) {
    if (argc >= 4 && strcmp(argv[1], "send") == 0) {
        return cmd_send(argv[2], argv[3]);
    }
    if (argc >= 2 && strcmp(argv[1], "list") == 0) {
        return cmd_list();
    }
    if (argc >= 2 && strcmp(argv[1], "folders") == 0) {
        return cmd_folders();
    }
    if (argc >= 4 && strcmp(argv[1], "get") == 0) {
        return cmd_get(argv[2], argv[3]);
    }
    if (argc >= 3 && strcmp(argv[1], "rm") == 0) {
        return cmd_rm(argv[2], argc >= 4 && strcmp(argv[3], "-r") == 0);
    }
    if (argc >= 2 && strcmp(argv[1], "library") == 0) {
        return cmd_library();
    }
    if (argc >= 2 && strcmp(argv[1], "remove") == 0) {
        return cmd_remove();
    }
    fprintf(stderr,
            "usage:\n"
            "  kindlemtp send <local file> <remote folder, e.g. /documents>\n"
            "  kindlemtp list\n"
            "  kindlemtp folders\n"
            "  kindlemtp rm <id> [-r]\n"
            "  kindlemtp get <id> <output file>\n"
            "  kindlemtp library\n"
            "  kindlemtp remove            (targets on stdin)\n");
    return 2;
}
