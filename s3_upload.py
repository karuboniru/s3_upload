#!/usr/bin/env python3
"""S3 Upload CLI — upload files to S3-compatible object storage.

Configuration: ~/.config/s3_upload.toml
History:       ~/.local/share/s3_upload/history.json
"""

import argparse
import datetime
import json
import mimetypes
import os
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path

import boto3
import tomli_w
from botocore.exceptions import BotoCoreError, ClientError

CONFIG_DIR = Path.home() / ".config"
CONFIG_FILE = CONFIG_DIR / "s3_upload.toml"
DATA_DIR = Path.home() / ".local" / "share" / "s3_upload"
HISTORY_FILE = DATA_DIR / "history.json"

MIME_TO_EXT = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/bmp": ".bmp",
    "image/tiff": ".tiff",
    "image/svg+xml": ".svg",
}
MIME_PRIORITY = ["image/png", "image/jpeg", "image/gif", "image/webp", "image/bmp"]

EXT_TO_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg",
               ".gif": "image/gif", ".webp": "image/webp", ".bmp": "image/bmp",
               ".tiff": "image/tiff", ".svg": "image/svg+xml"}


# ── helpers ──────────────────────────────────────────────────────────────────

def die(msg):
    print(msg, file=sys.stderr)
    sys.exit(1)


def load_config():
    if not CONFIG_FILE.exists():
        die(f"Config not found: {CONFIG_FILE}\nRun 's3-upload init' to configure.")
    with open(CONFIG_FILE, "rb") as f:
        return tomllib.load(f)


def save_config(cfg):
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    with open(CONFIG_FILE, "w") as f:
        f.write(tomli_w.dumps(cfg))
    os.chmod(CONFIG_FILE, 0o600)


def build_s3_key(basename):
    now = datetime.datetime.now()
    return f"{now.year:04d}/{now.month:02d}/{now.day:02d}/{basename}"


def build_public_url(cfg, key):
    prefix = cfg["url"]["public_prefix"].rstrip("/")
    return f"{prefix}/{key}"


def guess_content_type(filepath):
    ext = Path(filepath).suffix.lower()
    if ext in EXT_TO_MIME:
        return EXT_TO_MIME[ext]
    mime, _ = mimetypes.guess_type(filepath)
    return mime or "application/octet-stream"


def load_history():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not HISTORY_FILE.exists():
        return []
    try:
        with open(HISTORY_FILE) as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return []


def save_history(history):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(HISTORY_FILE, "w") as f:
        json.dump(history, f, indent=2, ensure_ascii=False)


def add_to_history(record):
    history = load_history()
    history.append(record)
    save_history(history)


def do_upload(local_path, display_basename):
    cfg = load_config()
    s3_cfg = cfg["s3"]
    client = boto3.client(
        "s3",
        endpoint_url=s3_cfg["endpoint_url"],
        aws_access_key_id=s3_cfg["access_key"],
        aws_secret_access_key=s3_cfg["secret_key"],
        region_name=s3_cfg.get("region", "auto"),
    )
    bucket = s3_cfg["bucket"]
    key = build_s3_key(display_basename)
    content_type = guess_content_type(local_path)
    file_size = Path(local_path).stat().st_size
    resolved = Path(local_path).resolve()

    print(f"Uploading {resolved}  ({file_size:,.0f} bytes)")
    print(f"  → s3://{bucket}/{key}")

    try:
        client.upload_file(
            str(local_path), bucket, key,
            ExtraArgs={"ContentType": content_type},
        )
    except (BotoCoreError, ClientError) as e:
        die(f"Upload failed: {e}")

    url = build_public_url(cfg, key)
    print(f"  URL: {url}")

    add_to_history({
        "path": str(resolved),
        "key": key,
        "url": url,
        "uploaded_at": datetime.datetime.now().isoformat(),
        "size": file_size,
    })
    return key, url


# ── clipboard detection ──────────────────────────────────────────────────────

def _try_clipboard_tool(cmd, input_data=None, timeout=5):
    """Run a clipboard tool, return CompletedProcess or None."""
    try:
        return subprocess.run(
            cmd, input=input_data, capture_output=True, timeout=timeout
        )
    except (subprocess.TimeoutExpired, FileNotFoundError, OSError):
        return None


def detect_clipboard_image():
    """Return (bytes_data, mime_type) if clipboard contains an image, else None."""
    # ── Wayland (wl-clipboard) ──
    r = _try_clipboard_tool(["wl-paste", "--list-types"])
    if r and r.returncode == 0:
        available = set(r.stdout.decode("utf-8", errors="replace").splitlines())
        for mime in MIME_PRIORITY:
            if mime in available:
                x = _try_clipboard_tool(["wl-paste", "--type", mime], timeout=10)
                if x and x.returncode == 0 and x.stdout:
                    return x.stdout, mime
        # Fallback: any other image/* type
        for mime in sorted(available):
            if mime.startswith("image/") and mime not in MIME_PRIORITY:
                x = _try_clipboard_tool(["wl-paste", "--type", mime], timeout=10)
                if x and x.returncode == 0 and x.stdout:
                    return x.stdout, mime

    # ── X11 (xclip) ──
    r = _try_clipboard_tool(["xclip", "-selection", "clipboard", "-t", "TARGETS", "-o"])
    if r and r.returncode == 0:
        available = set(r.stdout.decode("utf-8", errors="replace").splitlines())
        for mime in MIME_PRIORITY:
            if mime in available:
                x = _try_clipboard_tool(
                    ["xclip", "-selection", "clipboard", "-t", mime, "-o"], timeout=10
                )
                if x and x.returncode == 0 and x.stdout:
                    return x.stdout, mime
        for mime in sorted(available):
            if mime.startswith("image/") and mime not in MIME_PRIORITY:
                x = _try_clipboard_tool(
                    ["xclip", "-selection", "clipboard", "-t", mime, "-o"], timeout=10
                )
                if x and x.returncode == 0 and x.stdout:
                    return x.stdout, mime

    return None


def get_clipboard_text():
    """Return clipboard text or None if empty/unavailable."""
    # Wayland
    r = _try_clipboard_tool(["wl-paste"])
    if r and r.returncode == 0 and r.stdout.strip():
        return r.stdout.decode("utf-8", errors="replace").strip()

    # X11
    r = _try_clipboard_tool(["xclip", "-selection", "clipboard", "-o"])
    if r and r.returncode == 0 and r.stdout.strip():
        return r.stdout.decode("utf-8", errors="replace").strip()

    return None


# ── commands ─────────────────────────────────────────────────────────────────

def cmd_init(args):
    """Interactive configuration setup."""
    print("S3 Upload — Configuration")
    print("=" * 40)

    try:
        cfg = load_config()
    except SystemExit:
        cfg = {
            "s3": {"endpoint_url": "", "access_key": "", "secret_key": "",
                   "bucket": "", "region": "auto"},
            "url": {"public_prefix": ""},
        }

    s3 = cfg.setdefault("s3", {})
    url_sec = cfg.setdefault("url", {})

    s3["endpoint_url"] = input(f"S3 endpoint URL  [{s3.get('endpoint_url', '')}]: ") or s3.get("endpoint_url", "")
    s3["region"]       = input(f"S3 region        [{s3.get('region', 'auto')}]: ") or s3.get("region", "auto")
    s3["access_key"]   = input(f"Access key       [{s3.get('access_key', '')[:8]}…]: ") or s3.get("access_key", "")
    s3["secret_key"]   = input(f"Secret key       [{s3.get('secret_key', '')[:8]}…]: ") or s3.get("secret_key", "")
    s3["bucket"]       = input(f"Bucket name      [{s3.get('bucket', '')}]: ") or s3.get("bucket", "")
    url_sec["public_prefix"] = input(f"Public URL prefix [{url_sec.get('public_prefix', '')}]: ") or url_sec.get("public_prefix", "")

    save_config(cfg)
    print(f"\nConfig saved → {CONFIG_FILE}  (permissions: 600)")


def cmd_upload(args):
    """Upload a file from a local path."""
    filepath = Path(args.file)
    if not filepath.exists():
        die(f"File not found: {filepath}")
    if not filepath.is_file():
        die(f"Not a regular file: {filepath}")

    basename = args.name or filepath.name
    do_upload(str(filepath), basename)


def cmd_clip(args):
    """Upload from clipboard (image or text path)."""
    # 1. Try image
    detected = detect_clipboard_image()
    if detected:
        data, mime = detected
        ext = MIME_TO_EXT.get(mime, ".png")
        with tempfile.NamedTemporaryFile(
            suffix=ext, delete=False, prefix="s3clip_"
        ) as tmp:
            tmp.write(data)
            tmp_path = Path(tmp.name)

        try:
            print(f"Clipboard image detected  ({mime})")
            basename = args.name or f"clipboard_{datetime.datetime.now():%Y%m%d_%H%M%S}{ext}"
            do_upload(str(tmp_path), basename)
        finally:
            tmp_path.unlink(missing_ok=True)
        return

    # 2. Try text (file path)
    text = get_clipboard_text()
    if text:
        if os.path.isfile(text):
            print(f"Clipboard file path: {text}")
            basename = args.name or Path(text).name
            do_upload(text, basename)
            return
        else:
            die(f"Clipboard text is not a valid file path:\n  {text}")
    else:
        die("Clipboard is empty or inaccessible.\n"
            "Install wl-clipboard (Wayland) or xclip (X11).")


def cmd_delete(args):
    """Delete an uploaded file from S3 given its public URL."""
    cfg = load_config()
    history = load_history()

    matches = [r for r in history if r.get("url") == args.url]
    if not matches:
        partial = [r for r in history if args.url in r.get("url", "")]
        if partial:
            print(f"No exact match.  {len(partial)} partial matches (use full URL):", file=sys.stderr)
            for r in partial[-5:]:
                print(f"  {r['url']}", file=sys.stderr)
            sys.exit(1)
        die(f"URL not found in upload history:\n  {args.url}")

    s3_cfg = cfg["s3"]
    bucket = s3_cfg["bucket"]
    client = boto3.client(
        "s3",
        endpoint_url=s3_cfg["endpoint_url"],
        aws_access_key_id=s3_cfg["access_key"],
        aws_secret_access_key=s3_cfg["secret_key"],
        region_name=s3_cfg.get("region", "auto"),
    )

    for r in matches:
        key = r["key"]
        print(f"Deleting s3://{bucket}/{key}  ({r.get('uploaded_at','?')})")
        try:
            client.delete_object(Bucket=bucket, Key=key)
        except (BotoCoreError, ClientError) as e:
            die(f"Delete failed for {key}: {e}")

    history = [r for r in history if r.get("url") != args.url]
    save_history(history)
    print(f"Removed {len(matches)} entr{'y' if len(matches)==1 else 'ies'} from history.")


def cmd_history(args):
    """Show recent uploads."""
    history = load_history()

    if not history:
        print("No upload history.")
        return

    limit = args.n or len(history)
    entries = history[-limit:]

    term_width = os.get_terminal_size().columns
    date_w = 20
    url_w = max(30, min(80, term_width - date_w - 33))
    path_w = max(20, term_width - date_w - url_w - 4)

    print(f"{'Date':<{date_w}} {'Path':<{path_w}} {'URL':<{url_w}}")
    print("─" * min(date_w + path_w + url_w + 4, term_width))

    for r in entries:
        path = r.get("path", "?")
        url = r.get("url", "?")
        uploaded = r.get("uploaded_at", "?")

        if len(path) > path_w:
            path = "…" + path[-(path_w - 1):]
        if len(url) > url_w:
            url = url[:url_w - 1] + "…"

        print(f"{uploaded:<{date_w}} {path:<{path_w}} {url:<{url_w}}")


def cmd_config(args):
    """Show / get / set configuration."""
    cfg = load_config()

    if args.config_action == "show":
        for section_name, section in cfg.items():
            print(f"[{section_name}]")
            for key, value in section.items():
                if key in ("secret_key", "access_key") and value:
                    display = value[:8] + "…" if len(value) > 4 else "***"
                else:
                    display = value
                print(f"  {key} = {display}")
        print(f"\nConfig file: {CONFIG_FILE}")

    elif args.config_action == "get":
        parts = args.key.split(".")
        if len(parts) != 2 or parts[0] not in cfg or parts[1] not in cfg.get(parts[0], {}):
            die(f"Unknown key '{args.key}'. Use format: section.key")
        value = cfg[parts[0]][parts[1]]
        if parts[1] in ("secret_key",) and value:
            print(value[:8] + "…" if len(value) > 4 else "***")
        else:
            print(value)

    elif args.config_action == "set":
        parts = args.key.split(".")
        if len(parts) != 2 or parts[0] not in cfg:
            die(f"Invalid key '{args.key}'. Use format: section.key (e.g. s3.endpoint_url)")
        section, key = parts
        if key not in cfg[section]:
            die(f"Unknown key '{key}' in [{section}]")
        cfg[section][key] = args.value
        save_config(cfg)
        print(f"[{section}] {key} = {args.value}")


# ── CLI ──────────────────────────────────────────────────────────────────────

def build_parser():
    parser = argparse.ArgumentParser(
        prog="s3-upload",
        description="Upload files to S3-compatible object storage. "
                    "Uploaded files are organised by date: YYYY/MM/DD/filename.",
    )
    sub = parser.add_subparsers(dest="command")

    # init
    sub.add_parser("init", help="Interactive configuration setup")

    # upload
    up = sub.add_parser("upload", help="Upload a file from the local filesystem")
    up.add_argument("file", help="Path to the file to upload")
    up.add_argument("-n", "--name", help="Override the filename in the S3 key")

    # clip
    cl = sub.add_parser("clip", help="Upload an image or file path from the clipboard")
    cl.add_argument("-n", "--name", help="Override the filename in the S3 key")

    # history
    hist = sub.add_parser("history", help="Show recent uploads")
    hist.add_argument("-n", type=int, metavar="N", help="Show only the last N entries")

    # delete
    dl = sub.add_parser("delete", help="Delete an uploaded file from S3 by its public URL")
    dl.add_argument("url", help="The public URL of the file to delete")

    # config
    cfg = sub.add_parser("config", help="Show, get, or set a configuration value")
    cfg.set_defaults(config_action="show")
    cfg_action = cfg.add_subparsers(dest="config_action")

    # config show
    cfg_action.add_parser("show", help="Show all configuration")

    # config get
    cfg_get = cfg_action.add_parser("get", help="Get a single config value")
    cfg_get.add_argument("key", help="Config key (e.g. s3.endpoint_url)")

    # config set
    cfg_set = cfg_action.add_parser("set", help="Set a config value")
    cfg_set.add_argument("key", help="Config key (e.g. url.public_prefix)")
    cfg_set.add_argument("value", help="New value")

    return parser


def main():
    parser = build_parser()
    args = parser.parse_args()

    if args.command is None:
        parser.print_help()
        sys.exit(1)

    commands = {
        "init":    cmd_init,
        "upload":  cmd_upload,
        "clip":    cmd_clip,
        "delete":  cmd_delete,
        "history": cmd_history,
        "config":  cmd_config,
    }
    commands[args.command](args)


if __name__ == "__main__":
    main()
