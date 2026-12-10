"""
Phase 2 Cloud Drive OAuth & Backup Sync for CrateForge.

Supports direct OAuth 2.0 + PKCE authentication (loopback redirect listener on
127.0.0.1) and `.cfbackup` snapshot upload / listing / download for:
  - Google Drive (API v3, `drive.file` least-privilege scope)
  - Dropbox (API v2, PKCE public-client flow)

Uses Python standard library (`urllib`, `http.server`, `hashlib`, `secrets`) so
zero third-party cloud SDK bloat or native binaries are required.
"""

import base64
import hashlib
import http.server
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from db.database import DB_DIR

DEFAULT_CLOUD_TOKENS_PATH = DB_DIR / "cloud_tokens.json"
REMOTE_BACKUP_FOLDER_NAME = "CrateForge Backups"

PROVIDER_ENDPOINTS: Dict[str, Dict[str, str]] = {
    "google_drive": {
        "label": "Google Drive",
        "auth_url": "https://accounts.google.com/o/oauth2/v2/auth",
        "token_url": "https://oauth2.googleapis.com/token",
        "scope": "https://www.googleapis.com/auth/drive.file openid email profile",
        "env_client_id": "CRATEFORGE_GDRIVE_CLIENT_ID",
        "env_client_secret": "CRATEFORGE_GDRIVE_CLIENT_SECRET",
    },
    "dropbox": {
        "label": "Dropbox",
        "auth_url": "https://www.dropbox.com/oauth2/authorize",
        "token_url": "https://api.dropboxapi.com/oauth2/token",
        "scope": "files.content.write files.content.read account_info.read",
        "env_client_id": "CRATEFORGE_DROPBOX_APP_KEY",
        "env_client_secret": "CRATEFORGE_DROPBOX_APP_SECRET",
    },
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _validate_provider(provider: str) -> str:
    clean = (provider or "").strip().lower()
    if clean in {"gdrive", "google", "google-drive"}:
        clean = "google_drive"
    if clean not in PROVIDER_ENDPOINTS:
        raise ValueError(f"Unsupported cloud provider '{provider}'. Expected 'google_drive' or 'dropbox'.")
    return clean


def _empty_provider_record(provider: str) -> Dict[str, Any]:
    cfg = PROVIDER_ENDPOINTS[provider]
    return {
        "provider": provider,
        "label": cfg["label"],
        "client_id": os.environ.get(cfg["env_client_id"], "").strip(),
        "client_secret": os.environ.get(cfg["env_client_secret"], "").strip(),
        "access_token": "",
        "refresh_token": "",
        "expires_at": 0.0,
        "account_email": "",
        "account_name": "",
        "folder_id": "",
        "connected_at": "",
        "last_sync_at": "",
        "last_sync_file": "",
    }


def load_cloud_tokens(tokens_path: Path = DEFAULT_CLOUD_TOKENS_PATH) -> Dict[str, Dict[str, Any]]:
    data: Dict[str, Any] = {}
    if tokens_path.exists():
        try:
            loaded = json.loads(tokens_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            data = {}

    out: Dict[str, Dict[str, Any]] = {}
    for prov in PROVIDER_ENDPOINTS:
        base = _empty_provider_record(prov)
        stored = data.get(prov)
        if isinstance(stored, dict):
            for k, v in stored.items():
                if k in base and v is not None:
                    base[k] = v
        out[prov] = base
    return out


def save_cloud_tokens(
    tokens: Dict[str, Dict[str, Any]],
    tokens_path: Path = DEFAULT_CLOUD_TOKENS_PATH,
) -> Dict[str, Dict[str, Any]]:
    tokens_path.parent.mkdir(parents=True, exist_ok=True)
    tokens_path.write_text(json.dumps(tokens, indent=2), encoding="utf-8")
    try:
        os.chmod(tokens_path, 0o600)
    except Exception:
        pass
    return tokens


def get_cloud_auth_status(tokens_path: Path = DEFAULT_CLOUD_TOKENS_PATH) -> Dict[str, Any]:
    tokens = load_cloud_tokens(tokens_path)
    providers: Dict[str, Dict[str, Any]] = {}
    any_connected = False
    for prov, rec in tokens.items():
        connected = bool(rec.get("refresh_token") or rec.get("access_token"))
        if connected:
            any_connected = True
        providers[prov] = {
            "provider": prov,
            "label": PROVIDER_ENDPOINTS[prov]["label"],
            "connected": connected,
            "has_client_id": bool(str(rec.get("client_id") or "").strip()),
            "client_id": str(rec.get("client_id") or "").strip(),
            "client_secret_configured": bool(str(rec.get("client_secret") or "").strip()),
            "account_email": rec.get("account_email") or "",
            "account_name": rec.get("account_name") or "",
            "expires_at": rec.get("expires_at") or 0.0,
            "connected_at": rec.get("connected_at") or "",
            "last_sync_at": rec.get("last_sync_at") or "",
            "last_sync_file": rec.get("last_sync_file") or "",
        }
    return {
        "any_connected": any_connected,
        "providers": providers,
    }


def save_cloud_client_credentials(
    provider: str,
    client_id: str,
    client_secret: str = "",
    tokens_path: Path = DEFAULT_CLOUD_TOKENS_PATH,
) -> Dict[str, Any]:
    prov = _validate_provider(provider)
    cid = (client_id or "").strip()
    if not cid:
        raise ValueError(f"Please enter a valid {PROVIDER_ENDPOINTS[prov]['label']} Client ID / App Key.")
    tokens = load_cloud_tokens(tokens_path)
    tokens[prov]["client_id"] = cid
    if client_secret is not None:
        tokens[prov]["client_secret"] = client_secret.strip()
    save_cloud_tokens(tokens, tokens_path)
    return get_cloud_auth_status(tokens_path)


def disconnect_cloud_provider(
    provider: str,
    clear_client: bool = False,
    tokens_path: Path = DEFAULT_CLOUD_TOKENS_PATH,
) -> Dict[str, Any]:
    prov = _validate_provider(provider)
    tokens = load_cloud_tokens(tokens_path)
    rec = tokens[prov]
    preserved_cid = "" if clear_client else str(rec.get("client_id") or "")
    preserved_secret = "" if clear_client else str(rec.get("client_secret") or "")
    tokens[prov] = _empty_provider_record(prov)
    if preserved_cid:
        tokens[prov]["client_id"] = preserved_cid
    if preserved_secret:
        tokens[prov]["client_secret"] = preserved_secret
    save_cloud_tokens(tokens, tokens_path)
    return get_cloud_auth_status(tokens_path)


def _generate_pkce_pair() -> Tuple[str, str]:
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).decode("ascii").rstrip("=")
    return verifier, challenge


def _http_json_request(
    url: str,
    *,
    method: str = "GET",
    headers: Optional[Dict[str, str]] = None,
    body: Optional[bytes] = None,
    timeout: float = 20.0,
) -> Any:
    req = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            if not raw:
                return {}
            return json.loads(raw.decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"HTTP {exc.code} from cloud API: {err_body or exc.reason}") from exc


def _http_raw_request(
    url: str,
    *,
    method: str = "GET",
    headers: Optional[Dict[str, str]] = None,
    body: Optional[bytes] = None,
    timeout: float = 30.0,
) -> bytes:
    req = urllib.request.Request(url, data=body, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read()
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"HTTP {exc.code} from cloud API: {err_body or exc.reason}") from exc


def _open_url_in_browser(url: str) -> None:
    if sys.platform == "darwin":
        try:
            subprocess.Popen(["open", url], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except Exception:
            pass
    webbrowser.open(url)


def _exchange_oauth_code(
    provider: str,
    code: str,
    redirect_uri: str,
    code_verifier: str,
    client_id: str,
    client_secret: str = "",
) -> Dict[str, Any]:
    form: Dict[str, str] = {
        "client_id": client_id,
        "code": code,
        "redirect_uri": redirect_uri,
        "grant_type": "authorization_code",
        "code_verifier": code_verifier,
    }
    if client_secret:
        form["client_secret"] = client_secret

    encoded = urllib.parse.urlencode(form).encode("utf-8")
    return _http_json_request(
        PROVIDER_ENDPOINTS[provider]["token_url"],
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        body=encoded,
    )


def _fetch_provider_account_info(provider: str, access_token: str) -> Tuple[str, str]:
    try:
        if provider == "google_drive":
            info = _http_json_request(
                "https://www.googleapis.com/oauth2/v2/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            return str(info.get("email") or ""), str(info.get("name") or "")
        if provider == "dropbox":
            info = _http_json_request(
                "https://api.dropboxapi.com/2/users/get_current_account",
                method="POST",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json",
                },
                body=b"null",
            )
            name = ((info.get("name") or {}).get("display_name")) or ""
            return str(info.get("email") or ""), str(name)
    except Exception:
        pass
    return "", ""


def start_cloud_oauth_flow(
    provider: str,
    client_id: Optional[str] = None,
    client_secret: Optional[str] = None,
    timeout_seconds: int = 180,
    open_browser: bool = True,
    tokens_path: Path = DEFAULT_CLOUD_TOKENS_PATH,
) -> Dict[str, Any]:
    """Run an OAuth 2.0 + PKCE browser flow using an ephemeral 127.0.0.1 callback server."""
    prov = _validate_provider(provider)
    tokens = load_cloud_tokens(tokens_path)
    rec = tokens[prov]
    if client_id and client_id.strip():
        rec["client_id"] = client_id.strip()
    if client_secret is not None and client_secret.strip():
        rec["client_secret"] = client_secret.strip()

    eff_cid = str(rec.get("client_id") or "").strip()
    eff_secret = str(rec.get("client_secret") or "").strip()
    if not eff_cid:
        raise ValueError(
            f"No {PROVIDER_ENDPOINTS[prov]['label']} Client ID / App Key configured yet."
        )

    code_verifier, code_challenge = _generate_pkce_pair()
    state = secrets.token_urlsafe(24)
    result_box: Dict[str, Optional[str]] = {"code": None, "error": None, "state": None}
    done_event = threading.Event()

    class _CallbackHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            parsed = urlparse(self.path)
            if parsed.path != "/oauth/callback":
                self.send_response(404)
                self.end_headers()
                return
            qs = parse_qs(parsed.query)
            result_box["state"] = (qs.get("state") or [""])[0]
            result_box["code"] = (qs.get("code") or [None])[0]
            result_box["error"] = (qs.get("error_description") or qs.get("error") or [None])[0]
            done_event.set()

            ok = bool(result_box["code"]) and result_box["state"] == state
            label = PROVIDER_ENDPOINTS[prov]["label"]
            html = (
                "<!doctype html><html><body style='background:#0b0b0e;color:#f4f4f5;"
                "font-family:-apple-system,sans-serif;display:flex;align-items:center;"
                "justify-content:center;height:100vh;margin:0'>"
                "<div style='background:#141418;border:1px solid #27272a;border-radius:16px;"
                "padding:32px;max-width:420px;text-align:center'>"
                f"<h2 style='margin:0 0 8px;color:{'#10b981' if ok else '#ef4444'}'>"
                f"{'Connected to ' + label if ok else 'Authorization Failed'}</h2>"
                "<p style='color:#a1a1aa;font-size:14px;line-height:1.5'>"
                f"{'You can close this browser tab and return to CrateForge.' if ok else (result_box['error'] or 'Please try again in CrateForge.')}"
                "</p></div></body></html>"
            ).encode("utf-8")
            self.send_response(200 if ok else 400)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html)))
            self.end_headers()
            self.wfile.write(html)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    server = http.server.HTTPServer(("127.0.0.1", 0), _CallbackHandler)
    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}/oauth/callback"

    params: Dict[str, str] = {
        "client_id": eff_cid,
        "redirect_uri": redirect_uri,
        "response_type": "code",
        "scope": PROVIDER_ENDPOINTS[prov]["scope"],
        "state": state,
        "code_challenge": code_challenge,
        "code_challenge_method": "S256",
    }
    if prov == "google_drive":
        params["access_type"] = "offline"
        params["prompt"] = "consent"
    elif prov == "dropbox":
        params["token_access_type"] = "offline"

    auth_url = f"{PROVIDER_ENDPOINTS[prov]['auth_url']}?{urllib.parse.urlencode(params)}"

    srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
    srv_thread.start()
    try:
        if open_browser:
            _open_url_in_browser(auth_url)
        finished = done_event.wait(timeout=max(10, int(timeout_seconds)))
    finally:
        server.shutdown()
        server.server_close()

    if not finished:
        raise TimeoutError(
            f"Timed out waiting for {PROVIDER_ENDPOINTS[prov]['label']} browser sign-in."
        )
    if result_box["error"]:
        raise RuntimeError(f"{PROVIDER_ENDPOINTS[prov]['label']} declined sign-in: {result_box['error']}")
    if result_box["state"] != state or not result_box["code"]:
        raise RuntimeError("OAuth callback state mismatch or missing authorization code.")

    token_resp = _exchange_oauth_code(
        prov,
        code=result_box["code"],
        redirect_uri=redirect_uri,
        code_verifier=code_verifier,
        client_id=eff_cid,
        client_secret=eff_secret,
    )
    access_token = str(token_resp.get("access_token") or "")
    if not access_token:
        raise RuntimeError("OAuth token endpoint did not return an access_token.")
    expires_in = float(token_resp.get("expires_in") or 3600)
    email, display_name = _fetch_provider_account_info(prov, access_token)

    rec["access_token"] = access_token
    if token_resp.get("refresh_token"):
        rec["refresh_token"] = str(token_resp["refresh_token"])
    rec["expires_at"] = time.time() + max(60.0, expires_in - 60.0)
    rec["account_email"] = email
    rec["account_name"] = display_name
    rec["connected_at"] = _now_iso()
    tokens[prov] = rec
    save_cloud_tokens(tokens, tokens_path)

    return {
        "ok": True,
        "provider": prov,
        "auth_url": auth_url,
        "status": get_cloud_auth_status(tokens_path),
    }


def _ensure_valid_access_token(
    provider: str,
    tokens_path: Path = DEFAULT_CLOUD_TOKENS_PATH,
) -> Tuple[str, Dict[str, Any]]:
    prov = _validate_provider(provider)
    tokens = load_cloud_tokens(tokens_path)
    rec = tokens[prov]
    access_token = str(rec.get("access_token") or "").strip()
    refresh_token = str(rec.get("refresh_token") or "").strip()
    expires_at = float(rec.get("expires_at") or 0.0)

    if access_token and (expires_at == 0.0 or time.time() < expires_at):
        return access_token, rec

    if not refresh_token:
        if access_token:
            return access_token, rec
        raise RuntimeError(f"{PROVIDER_ENDPOINTS[prov]['label']} is not connected.")

    form: Dict[str, str] = {
        "client_id": str(rec.get("client_id") or "").strip(),
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    }
    if rec.get("client_secret"):
        form["client_secret"] = str(rec["client_secret"])

    resp = _http_json_request(
        PROVIDER_ENDPOINTS[prov]["token_url"],
        method="POST",
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        body=urllib.parse.urlencode(form).encode("utf-8"),
    )
    new_token = str(resp.get("access_token") or "")
    if not new_token:
        raise RuntimeError(f"Failed to refresh {PROVIDER_ENDPOINTS[prov]['label']} access token.")
    rec["access_token"] = new_token
    rec["expires_at"] = time.time() + max(60.0, float(resp.get("expires_in") or 3600) - 60.0)
    if resp.get("refresh_token"):
        rec["refresh_token"] = str(resp["refresh_token"])
    tokens[prov] = rec
    save_cloud_tokens(tokens, tokens_path)
    return new_token, rec


def _ensure_gdrive_backup_folder(access_token: str, rec: Dict[str, Any], tokens_path: Path) -> str:
    folder_id = str(rec.get("folder_id") or "").strip()
    if folder_id:
        return folder_id

    q = urllib.parse.quote(
        f"name='{REMOTE_BACKUP_FOLDER_NAME}' and mimeType='application/vnd.google-apps.folder' and trashed=false"
    )
    search_res = _http_json_request(
        f"https://www.googleapis.com/drive/v3/files?q={q}&fields=files(id,name)",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    files = search_res.get("files") or []
    if files:
        folder_id = str(files[0]["id"])
    else:
        created = _http_json_request(
            "https://www.googleapis.com/drive/v3/files",
            method="POST",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/json",
            },
            body=json.dumps(
                {
                    "name": REMOTE_BACKUP_FOLDER_NAME,
                    "mimeType": "application/vnd.google-apps.folder",
                }
            ).encode("utf-8"),
        )
        folder_id = str(created["id"])

    tokens = load_cloud_tokens(tokens_path)
    tokens["google_drive"]["folder_id"] = folder_id
    save_cloud_tokens(tokens, tokens_path)
    return folder_id


def _build_multipart_related(metadata: Dict[str, Any], file_bytes: bytes, content_type: str = "application/json") -> Tuple[bytes, str]:
    boundary = f"crateforge_{secrets.token_hex(12)}"
    meta_part = (
        f"--{boundary}\r\n"
        "Content-Type: application/json; charset=UTF-8\r\n\r\n"
        f"{json.dumps(metadata)}\r\n"
    ).encode("utf-8")
    file_header = (
        f"--{boundary}\r\n"
        f"Content-Type: {content_type}\r\n\r\n"
    ).encode("utf-8")
    closing = f"\r\n--{boundary}--\r\n".encode("utf-8")
    return meta_part + file_header + file_bytes + closing, f"multipart/related; boundary={boundary}"


def upload_backup_to_cloud(
    provider: str,
    local_backup_path: Path,
    tokens_path: Path = DEFAULT_CLOUD_TOKENS_PATH,
) -> Dict[str, Any]:
    """Upload a local `.cfbackup` file to Google Drive or Dropbox."""
    prov = _validate_provider(provider)
    backup_p = Path(local_backup_path)
    if not backup_p.is_file():
        raise FileNotFoundError(f"Backup file not found: {backup_p}")
    raw_bytes = backup_p.read_bytes()
    access_token, rec = _ensure_valid_access_token(prov, tokens_path)

    if prov == "google_drive":
        folder_id = _ensure_gdrive_backup_folder(access_token, rec, tokens_path)
        body, ctype = _build_multipart_related(
            {
                "name": backup_p.name,
                "parents": [folder_id],
                "mimeType": "application/json",
            },
            raw_bytes,
        )
        uploaded = _http_json_request(
            "https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart&fields=id,name,size,modifiedTime",
            method="POST",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": ctype,
            },
            body=body,
        )
        remote_id = str(uploaded.get("id") or "")
        remote_path = f"{REMOTE_BACKUP_FOLDER_NAME}/{uploaded.get('name') or backup_p.name}"
    else:
        target_path = f"/{REMOTE_BACKUP_FOLDER_NAME}/{backup_p.name}"
        api_arg = json.dumps(
            {
                "path": target_path,
                "mode": "overwrite",
                "autorename": False,
                "mute": True,
            }
        )
        uploaded = _http_json_request(
            "https://content.dropboxapi.com/2/files/upload",
            method="POST",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Content-Type": "application/octet-stream",
                "Dropbox-API-Arg": api_arg,
            },
            body=raw_bytes,
        )
        remote_id = str(uploaded.get("id") or target_path)
        remote_path = str(uploaded.get("path_display") or target_path)

    tokens = load_cloud_tokens(tokens_path)
    tokens[prov]["last_sync_at"] = _now_iso()
    tokens[prov]["last_sync_file"] = backup_p.name
    save_cloud_tokens(tokens, tokens_path)

    return {
        "ok": True,
        "provider": prov,
        "remote_id": remote_id,
        "remote_path": remote_path,
        "filename": backup_p.name,
        "size_bytes": len(raw_bytes),
        "uploaded_at": tokens[prov]["last_sync_at"],
    }


def list_cloud_backups(
    provider: str,
    limit: int = 25,
    tokens_path: Path = DEFAULT_CLOUD_TOKENS_PATH,
) -> List[Dict[str, Any]]:
    """List remote `.cfbackup` files from Google Drive or Dropbox."""
    prov = _validate_provider(provider)
    access_token, rec = _ensure_valid_access_token(prov, tokens_path)
    items: List[Dict[str, Any]] = []

    if prov == "google_drive":
        folder_id = _ensure_gdrive_backup_folder(access_token, rec, tokens_path)
        q = urllib.parse.quote(f"'{folder_id}' in parents and trashed=false and name contains '.cfbackup'")
        res = _http_json_request(
            f"https://www.googleapis.com/drive/v3/files?q={q}&orderBy=modifiedTime desc&pageSize={max(1, min(100, int(limit)))}&fields=files(id,name,size,modifiedTime)",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        for f in res.get("files") or []:
            items.append(
                {
                    "provider": prov,
                    "id": str(f.get("id") or ""),
                    "name": str(f.get("name") or ""),
                    "path": f"{REMOTE_BACKUP_FOLDER_NAME}/{f.get('name') or ''}",
                    "size_bytes": int(f.get("size") or 0),
                    "modified_at": str(f.get("modifiedTime") or ""),
                }
            )
    else:
        folder_path = f"/{REMOTE_BACKUP_FOLDER_NAME}"
        try:
            res = _http_json_request(
                "https://api.dropboxapi.com/2/files/list_folder",
                method="POST",
                headers={
                    "Authorization": f"Bearer {access_token}",
                    "Content-Type": "application/json",
                },
                body=json.dumps({"path": folder_path, "limit": max(1, min(100, int(limit)))}).encode("utf-8"),
            )
        except RuntimeError as exc:
            # First-time setup: folder may not exist on Dropbox yet
            if "not_found" in str(exc).lower():
                return []
            raise

        for entry in res.get("entries") or []:
            if entry.get(".tag") != "file":
                continue
            name = str(entry.get("name") or "")
            if not name.endswith(".cfbackup") and not name.endswith(".json"):
                continue
            items.append(
                {
                    "provider": prov,
                    "id": str(entry.get("path_lower") or entry.get("id") or name),
                    "name": name,
                    "path": str(entry.get("path_display") or f"{folder_path}/{name}"),
                    "size_bytes": int(entry.get("size") or 0),
                    "modified_at": str(entry.get("server_modified") or entry.get("client_modified") or ""),
                }
            )
        items.sort(key=lambda x: x["modified_at"], reverse=True)

    return items[:limit]


def download_cloud_backup(
    provider: str,
    remote_id_or_path: str,
    dest_dir: Optional[Path] = None,
    filename: Optional[str] = None,
    tokens_path: Path = DEFAULT_CLOUD_TOKENS_PATH,
) -> Path:
    """Download a remote `.cfbackup` file to a local staging directory for preview/restore."""
    prov = _validate_provider(provider)
    access_token, _ = _ensure_valid_access_token(prov, tokens_path)

    if prov == "google_drive":
        raw = _http_raw_request(
            f"https://www.googleapis.com/drive/v3/files/{urllib.parse.quote(remote_id_or_path)}?alt=media",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        default_name = filename or f"gdrive_restore_{int(time.time())}.cfbackup"
    else:
        api_arg = json.dumps({"path": remote_id_or_path})
        raw = _http_raw_request(
            "https://content.dropboxapi.com/2/files/download",
            method="POST",
            headers={
                "Authorization": f"Bearer {access_token}",
                "Dropbox-API-Arg": api_arg,
            },
        )
        default_name = filename or Path(remote_id_or_path).name or f"dropbox_restore_{int(time.time())}.cfbackup"

    # Verify downloaded payload is valid CrateForge JSON before saving locally
    parsed = json.loads(raw.decode("utf-8"))
    if not isinstance(parsed, dict) or ("tracks" not in parsed and "format" not in parsed):
        raise ValueError("Downloaded cloud file is not a valid CrateForge .cfbackup snapshot.")

    target_dir = Path(dest_dir) if dest_dir else (Path(tempfile.gettempdir()) / "crateforge_cloud_downloads")
    target_dir.mkdir(parents=True, exist_ok=True)
    safe_name = os.path.basename(default_name) or "cloud_restore.cfbackup"
    out_path = target_dir / safe_name
    out_path.write_bytes(raw)
    return out_path
