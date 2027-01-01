"""OneDrive (and other Windows cloud-sync) files, read from the file's own stat data - no extra API call.

With Files On-Demand, every file and folder OneDrive manages is a reparse point with a CLOUD tag. That is a sync placeholder,
not a link: the path doesn't lead anywhere else. Scans that skip "reparse points" to avoid loops therefore skipped the whole
OneDrive Desktop/Documents, so "what's taking up space in Documents" found nothing on many Windows 11 PCs.

A file that is "online-only" (not downloaded) uses no space on this PC, and READING it downloads it. Bulk scans (duplicates,
content search, indexing) must not read those: one "find duplicates" could download gigabytes. Reading one file the person
asked for is fine (Windows downloads it, as Explorer would).

Windows constants: FILE_ATTRIBUTE_REPARSE_POINT 0x400, FILE_ATTRIBUTE_OFFLINE 0x1000, FILE_ATTRIBUTE_RECALL_ON_OPEN 0x40000,
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS 0x400000; IO_REPARSE_TAG_CLOUD is 0x9000001A, its 16 variants differ in bits 12-15."""
from __future__ import annotations

import os
import stat

FILE_ATTRIBUTE_REPARSE_POINT = 0x400
FILE_ATTRIBUTE_OFFLINE = 0x1000
FILE_ATTRIBUTE_RECALL_ON_OPEN = 0x40000
FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS = 0x400000
IO_REPARSE_TAG_CLOUD = 0x9000001A
_CLOUD_MASK = 0xFFFF0FFF


def _stat(entry_or_path):
    if hasattr(entry_or_path, "st_mode"):
        return entry_or_path
    if hasattr(entry_or_path, "stat") and hasattr(entry_or_path, "is_dir") and hasattr(entry_or_path, "inode"):
        return entry_or_path.stat(follow_symlinks=False)          # os.DirEntry: cached from the directory listing
    return os.lstat(entry_or_path)


def is_cloud_placeholder(st) -> bool:
    """A reparse point whose tag is a cloud-sync placeholder (OneDrive Files On-Demand), not a link."""
    tag = getattr(st, "st_reparse_tag", 0) or 0
    return bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT) and (tag & _CLOUD_MASK) == IO_REPARSE_TAG_CLOUD


def is_link(entry_or_path) -> bool:
    """A symlink, junction or other reparse point that could lead somewhere else. Cloud placeholders are NOT links.
    Unreadable: treated as a link (scans skip it)."""
    try:
        st = _stat(entry_or_path)
    except OSError:
        return True
    if stat.S_ISLNK(st.st_mode):
        return True
    return bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT) and not is_cloud_placeholder(st)


def online_only(entry_or_path) -> bool:
    """Not on this PC yet: reading it would download it. Uses no local disk space."""
    try:
        st = _stat(entry_or_path)
    except OSError:
        return False
    return bool(getattr(st, "st_file_attributes", 0)
                & (FILE_ATTRIBUTE_RECALL_ON_DATA_ACCESS | FILE_ATTRIBUTE_RECALL_ON_OPEN | FILE_ATTRIBUTE_OFFLINE))
