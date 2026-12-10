"""Unit tests for Phase 2 Cloud Drive OAuth PKCE & Backup Sync (`core/cloud_sync.py`)."""

import json
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path
from unittest import mock

from core import cloud_sync


def test_credentials_and_disconnect_lifecycle() -> None:
    with tempfile.TemporaryDirectory() as td:
        tok_path = Path(td) / "cloud_tokens.json"

        st0 = cloud_sync.get_cloud_auth_status(tokens_path=tok_path)
        assert st0["any_connected"] is False
        assert st0["providers"]["google_drive"]["has_client_id"] is False
        assert st0["providers"]["dropbox"]["has_client_id"] is False

        st1 = cloud_sync.save_cloud_client_credentials(
            "dropbox",
            client_id="dbx-app-key-123",
            tokens_path=tok_path,
        )
        assert st1["providers"]["dropbox"]["has_client_id"] is True
        assert st1["providers"]["dropbox"]["client_id"] == "dbx-app-key-123"
        assert st1["providers"]["dropbox"]["connected"] is False

        # Save token manually and verify disconnect preserves client_id by default
        toks = cloud_sync.load_cloud_tokens(tok_path)
        toks["dropbox"]["access_token"] = "tok-xyz"
        toks["dropbox"]["refresh_token"] = "ref-xyz"
        toks["dropbox"]["account_email"] = "dj@example.com"
        cloud_sync.save_cloud_tokens(toks, tok_path)

        st2 = cloud_sync.get_cloud_auth_status(tok_path)
        assert st2["any_connected"] is True
        assert st2["providers"]["dropbox"]["connected"] is True
        assert st2["providers"]["dropbox"]["account_email"] == "dj@example.com"

        st3 = cloud_sync.disconnect_cloud_provider("dropbox", tokens_path=tok_path)
        assert st3["providers"]["dropbox"]["connected"] is False
        assert st3["providers"]["dropbox"]["has_client_id"] is True


def test_pkce_loopback_oauth_flow_end_to_end() -> None:
    with tempfile.TemporaryDirectory() as td:
        tok_path = Path(td) / "cloud_tokens.json"

        def _fake_open_url(url: str) -> None:
            parsed = urllib.parse.urlparse(url)
            qs = urllib.parse.parse_qs(parsed.query)
            redir = qs["redirect_uri"][0]
            state = qs["state"][0]
            assert qs["code_challenge_method"][0] == "S256"

            def _hit_callback() -> None:
                time.sleep(0.05)
                cb = f"{redir}?code=auth-code-99&state={urllib.parse.quote(state)}"
                with urllib.request.urlopen(cb, timeout=3.0) as resp:
                    assert resp.status == 200

            threading.Thread(target=_hit_callback, daemon=True).start()

        with (
            mock.patch.object(cloud_sync, "_open_url_in_browser", side_effect=_fake_open_url),
            mock.patch.object(
                cloud_sync,
                "_exchange_oauth_code",
                return_value={"access_token": "acc-1", "refresh_token": "ref-1", "expires_in": 3600},
            ),
            mock.patch.object(
                cloud_sync,
                "_fetch_provider_account_info",
                return_value=("stylistic@dj.test", "DJ Stylistic"),
            ),
        ):
            res = cloud_sync.start_cloud_oauth_flow(
                "google_drive",
                client_id="gdrive-client-id.apps.googleusercontent.com",
                timeout_seconds=10,
                tokens_path=tok_path,
            )

        assert res["ok"] is True
        st = res["status"]["providers"]["google_drive"]
        assert st["connected"] is True
        assert st["account_email"] == "stylistic@dj.test"
        assert st["account_name"] == "DJ Stylistic"


def test_gdrive_and_dropbox_upload_list_download() -> None:
    with tempfile.TemporaryDirectory() as td:
        tok_path = Path(td) / "cloud_tokens.json"
        snap_file = Path(td) / "crateforge_test.cfbackup"
        sample_payload = {"format": "crateforge-backup-v1", "tracks": [{"title": "Track A"}], "taxonomy": {"House": ["Deep House"]}}
        snap_text = json.dumps(sample_payload)
        snap_file.write_text(snap_text, encoding="utf-8")

        toks = cloud_sync.load_cloud_tokens(tok_path)
        for prov in ("google_drive", "dropbox"):
            toks[prov]["access_token"] = f"valid-{prov}"
            toks[prov]["refresh_token"] = f"refresh-{prov}"
            toks[prov]["expires_at"] = time.time() + 3600
        cloud_sync.save_cloud_tokens(toks, tok_path)

        # Google Drive flow
        def _fake_gdrive_json(url: str, *, method: str = "GET", headers=None, body=None, timeout=20.0):
            decoded = urllib.parse.unquote(url)
            if "files?q=" in decoded and "mimeType='application/vnd.google-apps.folder'" in decoded:
                return {"files": [{"id": "folder-cf-1", "name": "CrateForge Backups"}]}
            if "upload/drive/v3/files" in decoded:
                return {"id": "file-gd-1", "name": "crateforge_test.cfbackup", "size": len(snap_text)}
            if "orderBy=modifiedTime" in decoded:
                return {
                    "files": [
                        {
                            "id": "file-gd-1",
                            "name": "crateforge_test.cfbackup",
                            "size": str(len(snap_text)),
                            "modifiedTime": "2026-11-15T04:00:00Z",
                        }
                    ]
                }
            raise AssertionError(f"Unexpected URL: {url}")

        with (
            mock.patch.object(cloud_sync, "_http_json_request", side_effect=_fake_gdrive_json),
            mock.patch.object(cloud_sync, "_http_raw_request", return_value=snap_text.encode("utf-8")),
        ):
            up_gd = cloud_sync.upload_backup_to_cloud("google_drive", snap_file, tokens_path=tok_path)
            assert up_gd["ok"] is True
            assert up_gd["remote_id"] == "file-gd-1"

            lst_gd = cloud_sync.list_cloud_backups("google_drive", tokens_path=tok_path)
            assert len(lst_gd) == 1
            assert lst_gd[0]["name"] == "crateforge_test.cfbackup"

            dl_gd = cloud_sync.download_cloud_backup(
                "google_drive",
                "file-gd-1",
                dest_dir=Path(td) / "dl_gd",
                filename="crateforge_test.cfbackup",
                tokens_path=tok_path,
            )
            assert dl_gd.is_file()
            assert json.loads(dl_gd.read_text(encoding="utf-8"))["tracks"][0]["title"] == "Track A"

        # Dropbox flow
        def _fake_dbx_json(url: str, *, method: str = "GET", headers=None, body=None, timeout=20.0):
            if "content.dropboxapi.com/2/files/upload" in url:
                return {"id": "id:dbx1", "path_display": "/CrateForge Backups/crateforge_test.cfbackup"}
            if "api.dropboxapi.com/2/files/list_folder" in url:
                return {
                    "entries": [
                        {
                            ".tag": "file",
                            "id": "id:dbx1",
                            "name": "crateforge_test.cfbackup",
                            "path_lower": "/crateforge backups/crateforge_test.cfbackup",
                            "path_display": "/CrateForge Backups/crateforge_test.cfbackup",
                            "size": len(snap_text),
                            "server_modified": "2026-11-15T04:05:00Z",
                        }
                    ]
                }
            raise AssertionError(f"Unexpected DBX URL: {url}")

        with (
            mock.patch.object(cloud_sync, "_http_json_request", side_effect=_fake_dbx_json),
            mock.patch.object(cloud_sync, "_http_raw_request", return_value=snap_text.encode("utf-8")),
        ):
            up_dbx = cloud_sync.upload_backup_to_cloud("dropbox", snap_file, tokens_path=tok_path)
            assert up_dbx["ok"] is True

            lst_dbx = cloud_sync.list_cloud_backups("dropbox", tokens_path=tok_path)
            assert len(lst_dbx) == 1
            assert lst_dbx[0]["name"] == "crateforge_test.cfbackup"

            dl_dbx = cloud_sync.download_cloud_backup(
                "dropbox",
                lst_dbx[0]["id"],
                dest_dir=Path(td) / "dl_dbx",
                tokens_path=tok_path,
            )
            assert dl_dbx.is_file()
            assert json.loads(dl_dbx.read_text(encoding="utf-8"))["taxonomy"]["House"] == ["Deep House"]
