"""Box: find the folders, list lectures, download them, upload results."""
import hashlib
import json
import os
from dataclasses import dataclass

# Paths are appended to the Box connector's gateway URL. If the connector's
# "API Usage" example shows other prefixes, set these variables, no code change needed.
API = os.environ.get("BOX_API_PREFIX", "/2.0")
UPLOAD = os.environ.get("BOX_UPLOAD_PREFIX", "/upload")
PART = 32 * 1024 * 1024            # the gateway returns at most 64 MiB per response
MAX_UPLOAD = 49 * 1024 * 1024      # the gateway accepts 50 MiB including multipart overhead


@dataclass(frozen=True)
class BoxFile:
    id: str
    name: str
    sha1: str
    size: int
    course: str      # subfolder path under Inbox, "" at the top


class Box:
    def __init__(self, gateway):
        self.gw = gateway

    def items(self, folder_id):
        out, offset = [], 0
        while True:
            page = self.gw.request("GET", "box", f"{API}/folders/{folder_id}/items", params={
                "fields": "id,name,type,sha1,size", "limit": 1000, "offset": offset}).json()
            out += page["entries"]
            offset += len(page["entries"])
            if not page["entries"] or offset >= page["total_count"]:
                return out

    def ensure_folder(self, parent_id, path):
        """Return the id of a folder path below parent_id, creating what is missing."""
        for name in [p for p in path.split("/") if p]:
            found = [i for i in self.items(parent_id) if i["type"] == "folder" and i["name"].lower() == name.lower()]
            if found:
                parent_id = found[0]["id"]
            else:
                r = self.gw.request("POST", "box", f"{API}/folders", retries=0, ok=(409,),
                                    json={"name": name, "parent": {"id": parent_id}})
                made = r.json()
                if r.status_code == 409:        # another lecture made it a moment ago
                    made = made["context_info"]["conflicts"]
                    made = made[0] if isinstance(made, list) else made
                parent_id = made["id"]
        return parent_id

    def lectures(self, inbox_id, course=""):
        for i in self.items(inbox_id):
            if i["type"] == "folder":
                yield from self.lectures(i["id"], f"{course}/{i['name']}".strip("/"))
            elif i["type"] == "file":
                yield BoxFile(i["id"], i["name"], i["sha1"], i["size"], course)

    def download(self, f, dest):
        """Download in ranges, then check the size and sha1 against what Box reported."""
        tmp, digest, got = dest.with_suffix(".part"), hashlib.sha1(), 0
        with open(tmp, "wb") as out:
            while got < f.size:
                end = min(got + PART, f.size) - 1
                r = self.gw.request("GET", "box", f"{API}/files/{f.id}/content",
                                    headers={"Range": f"bytes={got}-{end}"})
                if r.status_code == 200 and got:
                    raise RuntimeError(f"Box ignored the Range header for {f.name}")
                if not r.content:
                    raise RuntimeError(f"Box returned an empty part for {f.name}")
                out.write(r.content)
                digest.update(r.content)
                got += len(r.content)
        if got != f.size or digest.hexdigest() != f.sha1:
            raise RuntimeError(f"{f.name}: download does not match Box's size and sha1")
        tmp.replace(dest)

    def upload(self, folder_id, name, path):
        """Upload a file, or a new version when the name is already there. Returns the file id."""
        size = path.stat().st_size
        if size > MAX_UPLOAD:
            raise RuntimeError(f"{name} is {size / 1048576:.0f} MiB; the Box connector accepts 50 MiB")
        old = [i for i in self.items(folder_id) if i["type"] == "file" and i["name"].lower() == name.lower()]
        attributes = {"name": name} if old else {"name": name, "parent": {"id": folder_id}}
        url = f"{UPLOAD}/files/{old[0]['id']}/content" if old else f"{UPLOAD}/files/content"
        with open(path, "rb") as fh:       # Box needs the attributes part before the file part
            r = self.gw.request("POST", "box", url, retries=0, files=[
                ("attributes", (None, json.dumps(attributes), "application/json")),
                ("file", (name, fh, "application/octet-stream"))])
        return r.json()["entries"][0]["id"]
