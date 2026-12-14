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
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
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
    fprintf(stderr,
            "usage:\n"
            "  kindlemtp send <local file> <remote folder, e.g. /documents>\n"
            "  kindlemtp list\n"
            "  kindlemtp folders\n"
            "  kindlemtp rm <id> [-r]\n"
            "  kindlemtp get <id> <output file>\n");
    return 2;
}
