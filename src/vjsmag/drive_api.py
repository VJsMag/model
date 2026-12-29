"""Opt-in Google Drive metadata adapter; use a read-only OAuth token from an operator.

No search outside the selected root, content downloads, mutations or token logging.
This adapter is not used by the demo and must be run only in the private environment.
"""
from http.client import HTTPSConnection
import json
import re
from urllib.parse import urlencode
from .drive import Item


class DriveMetadata:
    def __init__(self, token: str, root: str, *, timeout_s: float = 10):
        if not token or any(c in token for c in "\r\n") or not 0<timeout_s<=60:
            raise ValueError("invalid_configuration")
        self._validate_id(root)
        self._token=token
        self._allowed_parents={root}
        self._timeout=timeout_s

    @staticmethod
    def _validate_id(value: str):
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,256}",value):
            raise ValueError("invalid_drive_id")

    def _get(self, params: dict) -> dict:
        connection=HTTPSConnection("www.googleapis.com",timeout=self._timeout)
        try:
            connection.request("GET","/drive/v3/files?"+urlencode(params),
                               headers={"Authorization":"Bearer "+self._token,"Accept":"application/json"})
            response=connection.getresponse()
            if response.status!=200:
                raise ValueError("drive_metadata_unavailable")
            data=response.read(2_000_001)
            if len(data)>2_000_000:
                raise ValueError("drive_page_limit")
            result=json.loads(data)
            if type(result) is not dict:
                raise ValueError("invalid_drive_response")
            return result
        finally:
            connection.close()

    def list_children(self, parent: str, page_token: str | None):
        self._validate_id(parent)
        if parent not in self._allowed_parents:
            raise ValueError("outside_authorized_root")
        params={"q":f"'{parent}' in parents and trashed = false","pageSize":100,
                "fields":"nextPageToken,incompleteSearch,files(id,name,mimeType,parents,version)",
                "spaces":"drive","supportsAllDrives":"true","includeItemsFromAllDrives":"true"}
        if page_token:
            if len(page_token)>4096:
                raise ValueError("page_token_limit")
            params["pageToken"]=page_token
        page=self._get(params)
        if page.get("incompleteSearch"):
            raise ValueError("incomplete_inventory")
        items=[]
        folder_ids=set()
        for row in page.get("files",[]):
            if row.get("parents")!=[parent]:
                raise ValueError("ambiguous_parent")
            self._validate_id(row["id"])
            if not row.get("version"):
                raise ValueError("missing_revision")
            item=Item(row["id"],parent,str(row["version"]),row["name"],row["mimeType"],
                      row["mimeType"]=="application/vnd.google-apps.shortcut")
            items.append(item)
            if item.mime=="application/vnd.google-apps.folder":
                folder_ids.add(item.id)
        self._allowed_parents.update(folder_ids)
        return items,page.get("nextPageToken")
