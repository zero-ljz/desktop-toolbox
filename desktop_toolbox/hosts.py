"""Manage a marked section of the local Hosts file without reserializing other lines."""

import codecs
import difflib
import ipaddress
import os
import re
import socket
import tempfile
from pathlib import Path

from filelock import FileLock

from .hosts_write import CHANGED, digest, replace_hosts, system_path
from .network_dns import system_lookup
from .network_interfaces import domain_input

_BEGIN = b"# BEGIN Desktop Toolbox Hosts"
_END = b"# END Desktop Toolbox Hosts"
_DISABLED = "# disabled: "


def _rule(row):
    if not isinstance(row, dict) or type(row.get("enabled")) is not bool:
        raise ValueError("Hosts 规则格式无效。")
    ip = row.get("ip")
    if not isinstance(ip, str) or "%" in ip:
        raise ValueError("请输入有效的 IPv4 或 IPv6 地址。")
    try:
        ip = str(ipaddress.ip_address(ip.strip()))
    except ValueError:
        raise ValueError("请输入有效的 IPv4 或 IPv6 地址。") from None
    domain = domain_input(row.get("domain")).rstrip(".").lower()
    try:
        socket.inet_aton(domain)
    except OSError:
        pass
    else:
        raise ValueError("域名不能是 IP 地址。")
    note = row.get("note", "")
    if not isinstance(note, str) or len(note) > 300 or not all(c.isprintable() for c in note):
        raise ValueError("备注须为单行文字，最多 300 个字符。")
    return dict(ip=ip, domain=domain, note=note.strip(), enabled=row["enabled"])


def _render(row):
    return (("" if row["enabled"] else _DISABLED) + row["ip"] + "\t" + row["domain"]
            + (" # " + row["note"] if row["note"] else "")).encode()


class _Document:
    def __init__(self, data):
        self.data = data
        self.version = digest(data)
        if b"\0" in data:
            raise ValueError("当前 Hosts 包含空字节，请先检查文件编码。")
        body = data.removeprefix(codecs.BOM_UTF8)
        self.lines = body.splitlines(keepends=True)
        markers = [(i, line.strip()) for i, line in enumerate(self.lines) if line.strip() in (_BEGIN, _END)]
        if markers and [marker for _, marker in markers] != [_BEGIN, _END]:
            raise ValueError("工具箱 Hosts 区块的起止标记不完整或重复，请检查原文件。")
        if markers:
            self.start, self.end = markers[0][0], markers[1][0] + 1
        else:
            # With no final newline, prepend a block so undo can remove it byte-for-byte.
            self.start = self.end = len(self.lines) if body.endswith((b"\r", b"\n")) else 0
        self.block = b"".join(self.lines[self.start:self.end])
        self.rules = []
        for i in range(self.start + 1, self.end - 1):
            try:
                line = self.lines[i].decode().strip()
                enabled = not line.startswith(_DISABLED)
                entry, _, note = line.removeprefix(_DISABLED).partition("#")
                ip, domain = entry.split()
                self.rules.append(_rule(dict(ip=ip, domain=domain, note=note, enabled=enabled)))
            except ValueError:
                raise ValueError(f"工具箱区块第 {i + 1} 行无法识别，请检查原文件。") from None

    def replace(self, block):
        bom = codecs.BOM_UTF8 if self.data.startswith(codecs.BOM_UTF8) else b""
        return bom + b"".join(self.lines[:self.start]) + block + b"".join(self.lines[self.end:])

    def external(self):
        for i, raw in enumerate(self.lines):
            if self.start <= i < self.end:
                continue
            line = raw.decode("utf-8", "replace").rstrip("\r\n")
            fields = line.partition("#")[0].split()
            if len(fields) < 2:
                continue
            try:
                ip = ipaddress.ip_address(fields[0])
            except ValueError:
                continue
            yield i + 1, line, ip, fields[1:]

    def proposed(self, rules):
        if not isinstance(rules, list):
            raise ValueError("Hosts 规则格式无效。")
        rows = [_rule(row) for row in rules]
        active = set()
        for row in rows:
            if row["enabled"]:
                key = (row["domain"], ipaddress.ip_address(row["ip"]).version)
                if key in active:
                    raise ValueError(f"{key[0]} 有多条已启用的 IPv{key[1]} 草稿规则。")
                active.add(key)
        for number, line, ip, names in self.external():
            for name in names:
                if (name.rstrip(".").lower(), ip.version) in active:
                    raise ValueError(f"{name} 与 Hosts 第 {number} 行冲突：{line}")
        if rows == self.rules:
            return self.block
        if not rows:
            return b""
        ending = re.search(rb"\r\n|\r|\n", self.block or self.data)
        newline = ending[0] if ending else os.linesep.encode()
        return newline.join([_BEGIN, *map(_render, rows), _END, b""])


class HostsTool:
    def __init__(self, directory, path=None):
        self._directory = Path(directory)
        self._path = path if path is not None else system_path()
        self._backup = self._directory / "last.backup"
        self._pending = self._directory / "pending.backup"

    def _document(self):
        return _Document(self._path.read_bytes())

    def _history(self, doc):
        # A pending backup may survive a crash between the system replacement and
        # its final rename. The managed-block digest identifies a completed write.
        block_hash = digest(doc.block)
        for path in (self._pending, self._backup):
            try:
                with path.open("rb") as stream:
                    header = stream.readline(100)
            except FileNotFoundError:
                continue
            if header == f"apply {block_hash}\n".encode():
                return path
            if header == f"undo {block_hash}\n".encode():
                return None
        return None

    def _view(self, doc):
        return {"version": doc.version, "rules": doc.rules, "path": str(self._path),
                "canUndo": self._history(doc) is not None}

    def snapshot(self):
        return self._view(self._document())

    def search(self, query="", offset=0):
        if not isinstance(query, str) or type(offset) is not int or offset < 0:
            raise ValueError("搜索参数无效。")
        query = query.strip().casefold()
        rows, count = [], 0
        for number, line, ip, names in self._document().external():
            if query in line.casefold():
                if offset <= count < offset + 50:
                    rows.append(dict(line=number, ip=str(ip), domains=names, raw=line))
                count += 1
        return {"rows": rows, "total": count}

    def verify(self, ip, domain):
        row = _rule(dict(ip=ip, domain=domain, enabled=True))
        result = system_lookup(row["domain"], "AAAA" if ":" in row["ip"] else "A")
        return {"expected": row["ip"], "actual": result["values"], "error": result["error"],
                "matches": any(ipaddress.ip_address(v) == ipaddress.ip_address(row["ip"]) for v in result["values"])}

    def validate(self, row):
        return _rule(row)

    def _plan(self, doc, rules):
        if rules is not None:
            return doc.proposed(rules)
        last = self._history(doc)
        if not last:
            raise ValueError("当前工具箱区块没有可撤销的修改。")
        with last.open("rb") as stream:
            stream.readline(100)
            previous = _Document(stream.read())
        # Restoring a previously active rule can conflict with a newly added external alias.
        doc.proposed(previous.rules)
        block = previous.block
        if block and doc.end < len(doc.lines) and not block.endswith((b"\r", b"\n")):
            ending = re.search(rb"\r\n|\r|\n", block)
            block += ending[0] if ending else os.linesep.encode()
        return block

    def preview(self, version, rules):
        doc = self._document()
        if rules is not None and doc.version != version:
            raise ValueError(CHANGED)
        block = self._plan(doc, rules)
        diff = difflib.unified_diff(doc.block.decode().splitlines(), block.decode().splitlines(), n=0, lineterm="")
        return {"version": doc.version, "lines": [line for line in list(diff)[2:] if not line.startswith("@@")]}

    def apply(self, version, rules):
        self._directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with FileLock(self._directory / "write.lock", timeout=1):
            doc = self._document()
            if doc.version != version:
                raise ValueError(CHANGED)
            block = self._plan(doc, rules)
            if block == doc.block:
                return self._view(doc)
            if self._history(doc) == self._pending:
                self._pending.replace(self._backup)
            action = "undo" if rules is None else "apply"
            # First persist the original bytes, including comments and original encoding.
            temp = tempfile.NamedTemporaryFile(dir=self._directory, delete=False)
            staged = Path(temp.name)
            try:
                with temp:
                    temp.write(f"{action} {digest(block)}\n".encode())
                    temp.write(doc.data)
                    temp.flush()
                    os.fsync(temp.fileno())
                staged.replace(self._pending)
                try:
                    replace_hosts(self._path, doc.replace(block), doc.version)
                except (ValueError, OSError):
                    if self._document().block == doc.block:
                        self._pending.unlink(missing_ok=True)
                    raise
                self._pending.replace(self._backup)
            finally:
                staged.unlink(missing_ok=True)
            return self.snapshot()
