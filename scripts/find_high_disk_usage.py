#!/usr/bin/env python3
"""
find_high_disk_usage.py

Scan a target directory (default /home) and report the largest immediate
subdirectories (depth=1). Useful to find which user folders or subdirs
are consuming the most disk space.

Features:
 - Reports sizes in human-readable units
 - Can filter by absolute size (e.g. 2G) or percent of filesystem (e.g. 5%)
 - Optionally restricts scan to the same filesystem (don't cross mounts)
 - Handles permission errors gracefully
 - Default behavior: show top 10 largest items under /home

Examples:
  # Show top 20 largest entries under /home
  ./find_high_disk_usage.py --target /home --top 20

  # Show entries under /home using >= 2 GiB
  ./find_high_disk_usage.py --min-size 2G

  # Show entries using >= 5% of the filesystem containing /home
  ./find_high_disk_usage.py --percent 5

  # Don't cross filesystem boundaries (skip mounted filesystems inside /home)
  ./find_high_disk_usage.py --one-file-system
"""
from __future__ import annotations
import argparse
import os
import stat
import shutil
import sys
from typing import Optional, Tuple, List

def parse_size(size_str: str) -> int:
    """
    Parse human size string into bytes. Accepts suffixes K, M, G, T (case-insensitive).
    Examples: "512M", "2G", "100K", "123"
    """
    if size_str is None:
        raise ValueError("size_str is None")
    s = size_str.strip().upper()
    if s.endswith("B"):
        s = s[:-1]
    multipliers = {"K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4}
    if s and s[-1] in multipliers:
        try:
            val = float(s[:-1])
        except ValueError:
            raise argparse.ArgumentTypeError(f"Invalid size: {size_str}")
        return int(val * multipliers[s[-1]])
    try:
        return int(s)
    except ValueError:
        raise argparse.ArgumentTypeError(f"Invalid size: {size_str}")

def human_readable(num_bytes: int) -> str:
    for unit in ("B", "K", "M", "G", "T"):
        if abs(num_bytes) < 1024.0 or unit == "T":
            return f"{num_bytes:3.1f}{unit}"
        num_bytes /= 1024.0
    return f"{num_bytes:.1f}T"

def get_dir_size(path: str, root_dev: Optional[int]=None, one_fs: bool=False) -> int:
    """
    Walk directory and sum sizes of files (bytes).
    If one_fs=True and root_dev provided, skip files/dirs whose st_dev differs.
    """
    total = 0
    # Walk with os.walk (does not follow symlinks by default)
    for dirpath, dirnames, filenames in os.walk(path, onerror=lambda e: None):
        # Optionally prune directories that are on different device
        if one_fs and root_dev is not None:
            try:
                dir_stat = os.lstat(dirpath)
            except Exception:
                # Permission error or removed path — skip
                continue
            if dir_stat.st_dev != root_dev:
                # Prune: don't descend into these dirs
                dirnames[:] = []
                continue

        for fname in filenames:
            fp = os.path.join(dirpath, fname)
            try:
                st = os.lstat(fp)
            except (PermissionError, FileNotFoundError, OSError):
                continue
            # Count file size (for symlinks include the link target size if it's a regular file
            # when follow is used; but we use lstat and always include st_size)
            total += st.st_size
    return total

def list_immediate_subdirs(target: str) -> List[str]:
    items = []
    try:
        for name in os.listdir(target):
            full = os.path.join(target, name)
            items.append(full)
    except Exception as e:
        print(f"ERROR: cannot list {target}: {e}", file=sys.stderr)
    return items

def get_fs_total_bytes(path: str) -> int:
    try:
        usage = shutil.disk_usage(path)
        return usage.total
    except Exception:
        # Fallback to statvfs
        st = os.statvfs(path)
        return st.f_blocks * st.f_frsize

def main(argv=None):
    p = argparse.ArgumentParser(
        description="Find high disk usage under a directory (default /home)."
    )
    p.add_argument("--target", "-d", default="/home",
                   help="Directory to scan (default: /home). Scans immediate children by default.")
    p.add_argument("--top", "-n", type=int, default=10,
                   help="Show top N items (default 10).")
    p.add_argument("--min-size", "-m", type=str, default=None,
                   help="Only show items >= size (e.g. 2G, 500M).")
    p.add_argument("--percent", "-p", type=float, default=None,
                   help="Only show items >= percent of filesystem (e.g. 5 means 5%%).")
    p.add_argument("--one-file-system", action="store_true",
                   help="Don't cross filesystem boundaries (skip mounted filesystems inside target).")
    p.add_argument("--include-files", action="store_true",
                   help="Also include files (not only immediate directories) when target contains files.")
    args = p.parse_args(argv)

    target = args.target
    if not os.path.exists(target):
        print(f"Target path does not exist: {target}", file=sys.stderr)
        return 2

    try:
        root_stat = os.lstat(target)
        root_dev = root_stat.st_dev
    except Exception:
        root_dev = None

    fs_total = get_fs_total_bytes(target)

    min_size_bytes = None
    if args.min_size:
        try:
            min_size_bytes = parse_size(args.min_size)
        except Exception as e:
            print(f"Invalid --min-size value: {e}", file=sys.stderr)
            return 2

    # Build list of items to check: immediate children under target (files and dirs)
    raw_items = list_immediate_subdirs(target)
    if args.include_files:
        # include files in the listing as well (list_immediate_subdirs already included both)
        pass

    results: List[Tuple[str, int]] = []
    for item in raw_items:
        # If user wants only directories and item is a file and include_files not set, skip
        if not args.include_files and not os.path.isdir(item):
            continue
        try:
            size = get_dir_size(item, root_dev=root_dev, one_fs=args.one_file_system)
        except Exception:
            size = 0
        results.append((item, size))

    # Sort descending by size
    results.sort(key=lambda t: t[1], reverse=True)

    # Filter by percent or min size
    filtered = []
    for path, size in results:
        meets = True
        if args.percent is not None:
            percent_of_fs = (size / fs_total * 100) if fs_total > 0 else 0.0
            if percent_of_fs < args.percent:
                meets = False
        if min_size_bytes is not None and size < min_size_bytes:
            meets = False
        if meets:
            filtered.append((path, size))

    # If user supplied a filter, show all matches; otherwise show top N
    to_display = filtered if (args.percent is not None or min_size_bytes is not None) else results[:args.top]

    # Print header
    print(f"{'Size':>10}  {'%FS':>6}  Path")
    print("-" * 60)
    for path, size in to_display:
        percent_of_fs = (size / fs_total * 100) if fs_total > 0 else 0.0
        print(f"{human_readable(size):>10}  {percent_of_fs:6.2f}%  {path}")

    return 0

if __name__ == "__main__":
    sys.exit(main())
