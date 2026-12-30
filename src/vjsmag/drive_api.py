"""Read-only Drive transport confined to a configured root."""

import json
from http.client import HTTPException
import re
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .drive import Item

FOLDER = "application/vnd.google-apps.folder"
SHORTCUT = "application/vnd.google-apps.shortcut"
DOCS = "application/vnd.google-apps.document"
SHEETS = "application/vnd.google-apps.spreadsheet"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
MAX_CONTENT_BYTES = 8 * 1024 * 1024
MAX_METADATA_BYTES = 2_000_000
FILE_FIELDS = "id,name,mimeType,parents,version,modifiedTime,size,trashed,capabilities(canDownload)"
EXPORT_MIMES = {DOCS: "text/plain", SHEETS: XLSX}
CONTENT_MIMES = frozenset({
    DOCS, SHEETS, XLSX, "text/plain", "text/csv", "text/tab-separated-values",
    "text/markdown", "text/x-markdown", "text/html", "application/pdf", "application/zip",
})


class DriveUnavailable(ValueError):
    """A safe, fixed error code with no origin data."""


class DriveChanged(ValueError):
    """Previously observed scope or revision no longer holds."""


def valid_id(value: object) -> bool:
    return type(value) is str and re.fullmatch(r"[A-Za-z0-9_-]{1,256}", value) is not None


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class DriveMetadata:
    def __init__(self, token: str, root: str, *, timeout_s: float = 10):
        if not token or len(token) > 8192 or not token.isascii() or any(
            char.isspace() or not char.isprintable() for char in token
        ) or not 0 < timeout_s <= 60:
            raise ValueError("invalid_configuration")
        self._validate_id(root)
        self.root = root
        self._token = token
        self._paths: dict[str, tuple[str, ...]] = {root: ()}
        self._timeout = timeout_s
        self._opener = build_opener(NoRedirect())
        self._drive_id: str | None = None

    @staticmethod
    def _validate_id(value: object) -> None:
        if not valid_id(value):
            raise ValueError("invalid_drive_id")

    def _request(self, path: str, params: dict[str, str | int], limit: int) -> bytes:
        request = Request(
            "https://www.googleapis.com/drive/v3/" + path + "?" + urlencode(params),
            headers={"Authorization": "Bearer " + self._token, "Accept-Encoding": "identity"},
            method="GET",
        )
        try:
            with self._opener.open(request, timeout=self._timeout) as response:
                if response.status != 200 or response.headers.get("Content-Encoding", "identity") != "identity":
                    raise DriveUnavailable("unexpected_drive_response")
                raw = response.read(limit + 1)
        except HTTPError as exc:
            with exc:
                if exc.code in {404, 410}:
                    raise DriveChanged("scope_lost") from None
                if exc.code == 403:
                    try:
                        errors = json.loads(exc.read(16_384))["error"]["errors"]
                        denied = any(
                            item.get("reason") in {"insufficientFilePermissions", "fileNotDownloadable"}
                            for item in errors
                        )
                    except (OSError, ValueError, LookupError, TypeError, AttributeError, RecursionError):
                        denied = False
                    if denied:
                        raise DriveChanged("scope_lost") from None
            raise DriveUnavailable("drive_request_failed") from None
        except (URLError, OSError, HTTPException):
            raise DriveUnavailable("drive_request_failed") from None
        if len(raw) > limit:
            raise DriveUnavailable("drive_response_limit")
        return raw

    def _metadata(self, path: str, params: dict[str, str | int]) -> dict:
        try:
            result = json.loads(self._request(path, params, MAX_METADATA_BYTES))
        except (UnicodeError, json.JSONDecodeError, RecursionError):
            raise DriveUnavailable("invalid_drive_response") from None
        if type(result) is not dict:
            raise DriveUnavailable("invalid_drive_response")
        return result

    def _get(self, params: dict[str, str | int]) -> dict:
        """List a provider page. Kept separate for an injected test transport."""
        return self._metadata("files", params)

    def verify_root(self) -> None:
        status = self._metadata("files/" + self.root, {
            "fields": "id,mimeType,trashed,driveId", "supportsAllDrives": "true",
        })
        if status.get("id") != self.root or status.get("mimeType") != FOLDER or status.get("trashed") is not False:
            raise DriveChanged("scope_lost")
        drive_id = status.get("driveId")
        if drive_id is not None and not valid_id(drive_id):
            raise DriveUnavailable("invalid_drive_response")
        self._drive_id = drive_id

    def _chain(self, chain: tuple[str, ...]) -> str:
        if len(chain) > 64 or len(set((self.root, *chain))) != len(chain) + 1:
            raise ValueError("invalid_parent_chain")
        parent = self.root
        for folder in chain:
            self._validate_id(folder)
            status = self._metadata("files/" + folder, {
                "fields": "id,mimeType,parents,trashed", "supportsAllDrives": "true",
            })
            if (
                status.get("id") != folder or status.get("parents") != [parent]
                or status.get("mimeType") != FOLDER or status.get("trashed") is not False
            ):
                raise DriveChanged("scope_lost")
            parent = folder
        return parent

    def _list(self, parent: str, page_token: str | None) -> tuple[list[Item], str | None]:
        params: dict[str, str | int] = {
            "q": f"'{parent}' in parents and trashed = false", "pageSize": 100,
            "fields": f"nextPageToken,incompleteSearch,files({FILE_FIELDS})",
            "spaces": "drive", "supportsAllDrives": "true", "includeItemsFromAllDrives": "true",
        }
        if self._drive_id is not None:
            params.update(corpora="drive", driveId=self._drive_id)
        if page_token is not None:
            if type(page_token) is not str or not page_token or len(page_token) > 4096:
                raise ValueError("invalid_page_token")
            params["pageToken"] = page_token
        page = self._get(params)
        if page.get("incompleteSearch", False) is not False:
            raise DriveUnavailable("incomplete_inventory")
        rows = page.get("files", [])
        following = page.get("nextPageToken")
        if type(rows) is not list or following is not None and (
            type(following) is not str or not following or len(following) > 4096
        ):
            raise DriveUnavailable("invalid_drive_response")
        items = []
        for row in rows:
            if type(row) is not dict or row.get("parents") != [parent] or row.get("trashed", False) is not False:
                raise DriveUnavailable("ambiguous_parent")
            self._validate_id(row.get("id"))
            version = row.get("version")
            if type(version) not in (int, str) or not re.fullmatch(r"[0-9]{1,32}", str(version)):
                raise DriveUnavailable("invalid_revision")
            title, mime, modified = row.get("name"), row.get("mimeType"), row.get("modifiedTime")
            if (
                type(title) is not str or len(title) > 4096 or type(mime) is not str or len(mime) > 256
                or modified is not None and (type(modified) is not str or len(modified) > 64)
            ):
                raise DriveUnavailable("invalid_drive_response")
            size = row.get("size")
            if size is not None and (type(size) not in (str, int) or not re.fullmatch(r"[0-9]{1,19}", str(size))):
                raise DriveUnavailable("invalid_drive_response")
            capabilities = row.get("capabilities", {})
            if type(capabilities) is not dict or "canDownload" in capabilities and (
                type(capabilities["canDownload"]) is not bool
            ):
                raise DriveUnavailable("invalid_drive_response")
            items.append(Item(row["id"], parent, str(version), title, mime, mime == SHORTCUT,
                              modified, int(size) if size is not None else None, capabilities.get("canDownload")))
        return items, following

    def list_children(self, parent: str, page_token: str | None) -> tuple[list[Item], str | None]:
        self._validate_id(parent)
        chain = self._paths.get(parent)
        if chain is None:
            raise ValueError("outside_authorized_root")
        self.verify_root()
        items, following = self.list_scoped(chain, page_token)
        self._paths.update({item.id: (*chain, item.id) for item in items if item.mime == FOLDER})
        return items, following

    def list_scoped(self, chain: tuple[str, ...], page_token: str | None) -> tuple[list[Item], str | None]:
        return self._list(self._chain(chain), page_token)

    def _check_file(self, chain: tuple[str, ...], item: Item) -> None:
        parent = self._chain(chain)
        if item.parent != parent or item.id == self.root or item.id in chain:
            raise DriveChanged("scope_lost")
        status = self._metadata("files/" + item.id, {"fields": FILE_FIELDS, "supportsAllDrives": "true"})
        if status.get("id") != item.id or status.get("parents") != [parent] or status.get("trashed") is not False:
            raise DriveChanged("scope_lost")
        if str(status.get("version")) != item.revision or status.get("mimeType") != item.mime:
            raise DriveChanged("revision_changed")
        capabilities = status.get("capabilities")
        if type(capabilities) is not dict or capabilities.get("canDownload") is not True:
            raise DriveChanged("scope_lost")

    def read_scoped(self, chain: tuple[str, ...], item: Item) -> bytes:
        self._validate_id(item.id)
        if item.shortcut or item.mime not in CONTENT_MIMES:
            raise ValueError("unsupported_content")
        self.check_scoped(chain, item)
        if item.size is not None and item.size > MAX_CONTENT_BYTES:
            raise DriveUnavailable("drive_response_limit")
        file_path = "files/" + item.id
        if item.mime in EXPORT_MIMES:
            raw = self._request(file_path + "/export", {"mimeType": EXPORT_MIMES[item.mime]}, MAX_CONTENT_BYTES)
        else:
            raw = self._request(file_path, {"alt": "media", "supportsAllDrives": "true"}, MAX_CONTENT_BYTES)
        self.check_scoped(chain, item)
        return raw

    def check_scoped(self, chain: tuple[str, ...], item: Item) -> None:
        self._validate_id(item.id)
        self.verify_root()
        self._check_file(chain, item)
