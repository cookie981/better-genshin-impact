#!/usr/bin/env python3
"""
生成 BetterGI 插件商店索引 store.json，发布模式下同时上传安装包。

索引格式见主程序仓库 Docs/design/plugin-store.md 第 3 节。输入：
- 构建产物目录（默认 artifacts/）：plugins/<插件标识>/plugin.json、<插件标识>-<版本>.zip、<包标识>.<版本>.nupkg；
- 商店信息 store/：store.base.json（源名称、分类、插件顺序）与 store/<插件标识>/ 下的 store.json、README.md、
  CHANGELOG.md、icon.png、cover.png、截图；
- 上一次发布的索引（store 分支的 store.json），用于保留历史版本。

插件的当前版本不在上一次的索引中、且不是预发布版本时，作为新版本加入：
1. zip 上传到 GitHub Release（以及 CNB Release），标签为 <插件标识>-<版本>；
2. nupkg 推送到 nuget.org，等它可以下载后，按 nuget.org 上的文件计算大小和 SHA256（nuget.org 会给包加仓库签名，
   与本地文件不同）；超时没等到时这一版先不写 nuget 来源，以后的发布会补上；
3. 合成版本条目：来源顺序为 zip（CNB 为主地址、GitHub 为镜像）在前，nuget 在后。

不带 --publish 时只生成索引，不上传任何内容：安装包地址按发布后的位置填写，哈希按本地文件计算，用于检查和预览。

环境变量：GITHUB_TOKEN（GitHub Release）、CNB_TOKEN（CNB 标签与 Release，可选）、NUGET_API_KEY（nuget.org，可选）。
依赖：requests；推送 NuGet 包需要 dotnet。
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests

# 仓库根目录
ROOT = Path(__file__).resolve().parents[2]

# 索引格式版本，与主程序 PluginStoreIndexParser.SchemaVersion 一致
SCHEMA_VERSION = 1

# 插件标识规则与保留标识，与主程序 PluginCompatibility 一致
ID_PATTERN = re.compile(r"^[a-z][a-z0-9_]{0,31}$")
RESERVED_IDS = {"builtin", "bgi", "onnxruntime"}

# 主程序能加载的最低开发包版本，与主程序 PluginCompatibility.MinSdkVersion 一致
MIN_SDK_VERSION = "0.66.3-alpha.1"

# 语义化版本 2.0 的严格格式
SEMVER_PATTERN = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-((?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*)(?:\.(?:0|[1-9]\d*|\d*[a-zA-Z-][0-9a-zA-Z-]*))*))?"
    r"(?:\+([0-9a-zA-Z-]+(?:\.[0-9a-zA-Z-]+)*))?$")

# 每个插件在索引中保留的版本数
KEEP_VERSIONS = 5

# 客户端的大小限制：索引 5 MB；图片建议不超过 1 MB；README 读取上限 1 MB
MAX_INDEX_BYTES = 5 * 1024 * 1024
MAX_IMAGE_BYTES = 1024 * 1024
MAX_README_BYTES = 1024 * 1024

# 截图数量上限，与客户端详情页一致
MAX_SCREENSHOTS = 8

# 下载地址
GITHUB_DOWNLOAD = "https://github.com/{repo}/releases/download/{tag}/{file}"
CNB_DOWNLOAD = "https://cnb.cool/{repo}/-/releases/download/{tag}/{file}"
NUGET_SOURCE = "https://api.nuget.org/v3/index.json"
NUGET_FLAT = "https://api.nuget.org/v3-flatcontainer/{id}/{version}/{id}.{version}.nupkg"

# HTTP 请求的超时（秒）与 User-Agent
HTTP_TIMEOUT = 60
USER_AGENT = "bettergi-plugins-store-ci"


class StoreError(Exception):
    """生成或发布失败，消息直接显示给维护者。"""


def log(message: str) -> None:
    """输出一行日志。"""
    print(message, flush=True)


# ---------------------------------------------------------------------------
# 版本号


def parse_semver(value: str) -> tuple[tuple[int, int, int], list[str]] | None:
    """解析严格格式的语义化版本，返回（主次修订号，预发布标识）；格式不对时返回 None。构建元数据不参与比较。"""
    match = SEMVER_PATTERN.match(value or "")
    if not match:
        return None
    core = (int(match.group(1)), int(match.group(2)), int(match.group(3)))
    pre = match.group(4).split(".") if match.group(4) else []
    return core, pre


def is_prerelease(value: str) -> bool:
    """是否为预发布版本。"""
    parsed = parse_semver(value)
    return parsed is not None and bool(parsed[1])


def compare_semver(a: str, b: str) -> int:
    """按语义化版本优先级比较，a 高返回正数。两个版本都必须合法。"""
    (core_a, pre_a), (core_b, pre_b) = parse_semver(a), parse_semver(b)  # type: ignore[misc]
    if core_a != core_b:
        return 1 if core_a > core_b else -1
    if not pre_a or not pre_b:
        # 正式版高于同号的预发布版
        return (not pre_a) - (not pre_b) if pre_a != pre_b else 0
    for x, y in zip(pre_a, pre_b):
        if x == y:
            continue
        x_num, y_num = x.isdigit(), y.isdigit()
        if x_num and y_num:
            return 1 if int(x) > int(y) else -1
        if x_num != y_num:
            # 数字标识低于字母标识
            return -1 if x_num else 1
        return 1 if x > y else -1
    return (len(pre_a) > len(pre_b)) - (len(pre_a) < len(pre_b))


def nuget_version(value: str) -> str:
    """NuGet 规范化版本：去掉构建元数据，小写。"""
    return value.split("+", 1)[0].lower()


# ---------------------------------------------------------------------------
# 输入


@dataclass
class BuiltPlugin:
    """一个插件的构建产物。"""

    manifest: dict[str, Any]
    zip_path: Path
    nupkg_path: Path | None

    @property
    def id(self) -> str:
        """插件标识。"""
        return self.manifest["id"]

    @property
    def version(self) -> str:
        """插件版本。"""
        return self.manifest["version"]

    @property
    def package_id(self) -> str:
        """NuGet 包标识，清单没有时为空。"""
        return self.manifest.get("package_id") or ""


@dataclass
class PluginMeta:
    """store/<插件标识>/ 下的商店信息。"""

    directory: Path
    data: dict[str, Any]
    changelog: dict[str, str] = field(default_factory=dict)


def read_json(path: Path) -> Any:
    """读取 UTF-8（可带 BOM）的 JSON 文件。"""
    return json.loads(path.read_text(encoding="utf-8-sig"))


def load_built(artifacts: Path) -> dict[str, BuiltPlugin]:
    """读取构建产物中的全部插件。"""
    plugins: dict[str, BuiltPlugin] = {}
    for manifest_path in sorted((artifacts / "plugins").glob("*/plugin.json")):
        manifest = read_json(manifest_path)
        plugin_id = manifest.get("id", "")
        version = manifest.get("version", "")
        if manifest_path.parent.name != plugin_id:
            raise StoreError(f"{manifest_path}：目录名与插件标识 {plugin_id} 不一致")
        zip_path = artifacts / f"{plugin_id}-{version}.zip"
        if not zip_path.is_file():
            raise StoreError(f"没有找到 {plugin_id} 的安装包 {zip_path.name}，请先构建")
        nupkg_path = None
        package_id = manifest.get("package_id") or ""
        if package_id:
            # dotnet pack 的文件名按 NuGet 规范化版本命名，包标识保持原样
            for candidate in (artifacts / f"{package_id}.{nuget_version(version)}.nupkg",
                              artifacts / f"{package_id}.{version}.nupkg"):
                if candidate.is_file():
                    nupkg_path = candidate
                    break
        plugins[plugin_id] = BuiltPlugin(manifest, zip_path, nupkg_path)
    return plugins


def parse_changelog(path: Path) -> dict[str, str]:
    """读取 CHANGELOG.md：每个版本一节，标题为“## 版本号”，到下一个二级标题为止。"""
    if not path.is_file():
        return {}
    entries: dict[str, str] = {}
    current: str | None = None
    lines: list[str] = []
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        heading = re.match(r"^##\s+v?(\S+)", line)
        if heading:
            if current is not None:
                entries[current] = "\n".join(lines).strip()
            current, lines = heading.group(1), []
        elif current is not None:
            lines.append(line)
    if current is not None:
        entries[current] = "\n".join(lines).strip()
    return entries


def load_metas(store_dir: Path) -> tuple[dict[str, Any], dict[str, PluginMeta]]:
    """读取 store.base.json 和每个插件的商店信息。"""
    base_path = store_dir / "store.base.json"
    if not base_path.is_file():
        raise StoreError(f"没有找到 {base_path}")
    base = read_json(base_path)
    metas: dict[str, PluginMeta] = {}
    for meta_path in sorted(store_dir.glob("*/store.json")):
        directory = meta_path.parent
        metas[directory.name] = PluginMeta(directory, read_json(meta_path), parse_changelog(directory / "CHANGELOG.md"))
    return base, metas


# ---------------------------------------------------------------------------
# 发布


def file_digest(path: Path) -> tuple[int, str]:
    """文件大小与 SHA256（小写十六进制）。"""
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(chunk)
    return path.stat().st_size, sha.hexdigest()


def check_response(response: requests.Response, action: str) -> requests.Response:
    """请求失败时抛出带响应内容的错误。"""
    if response.status_code >= 400:
        raise StoreError(f"{action}失败：HTTP {response.status_code} {response.text[:500]}")
    return response


class GitHubReleases:
    """GitHub Release：按标签创建或复用，上传同名文件时替换。"""

    def __init__(self, repo: str, token: str) -> None:
        """repo 为 owner/name。"""
        self.repo = repo
        self.session = requests.Session()
        self.session.headers.update({
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": USER_AGENT,
        })

    def ensure_release(self, tag: str, commit: str, title: str, body: str) -> dict[str, Any]:
        """取标签对应的 Release，没有时在指定提交上创建。"""
        url = f"https://api.github.com/repos/{self.repo}/releases/tags/{quote(tag)}"
        response = self.session.get(url, timeout=HTTP_TIMEOUT)
        if response.status_code == 200:
            return response.json()
        if response.status_code != 404:
            check_response(response, f"读取 GitHub Release {tag} ")
        response = self.session.post(f"https://api.github.com/repos/{self.repo}/releases", json={
            "tag_name": tag,
            "target_commitish": commit,
            "name": title,
            "body": body,
            "draft": False,
            "prerelease": False,
            "make_latest": "false",
        }, timeout=HTTP_TIMEOUT)
        return check_response(response, f"创建 GitHub Release {tag} ").json()

    def upload(self, release: dict[str, Any], path: Path) -> None:
        """上传文件；Release 中已有同名文件时先删除。"""
        for asset in release.get("assets", []):
            if asset.get("name") == path.name:
                check_response(self.session.delete(
                    f"https://api.github.com/repos/{self.repo}/releases/assets/{asset['id']}", timeout=HTTP_TIMEOUT),
                    f"删除 GitHub Release 文件 {path.name} ")
        upload_url = f"https://uploads.github.com/repos/{self.repo}/releases/{release['id']}/assets?name={quote(path.name)}"
        with path.open("rb") as stream:
            response = self.session.post(upload_url, data=stream, timeout=600, headers={
                "Content-Type": "application/zip",
                "Content-Length": str(path.stat().st_size),
            })
        check_response(response, f"上传 {path.name} 到 GitHub Release ")


class CnbReleases:
    """CNB Release：先把标签推到 CNB 仓库，再按标签创建或复用 Release 并上传文件。接口与主程序仓库的 cnb_release.py 相同。"""

    def __init__(self, repo: str, token: str) -> None:
        """repo 为 CNB 仓库路径，如 bettergi/bettergi-plugins。"""
        self.repo = repo
        self.token = token
        self.api = "https://api.cnb.cool"
        self.session = requests.Session()
        self.session.headers.update({
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
            "User-Agent": USER_AGENT,
        })

    def push_tag(self, tag: str, commit: str) -> None:
        """把提交和标签推到 CNB（不改动任何分支）。同名标签指向别的提交时覆盖：只有尚未写进索引的版本会走到这里。"""
        remote = f"https://cnb:{self.token}@cnb.cool/{self.repo}.git"
        result = subprocess.run(["git", "push", "--force", remote, f"{commit}:refs/tags/{tag}"],
                                cwd=ROOT, capture_output=True, text=True)
        if result.returncode != 0:
            raise StoreError(f"推送标签 {tag} 到 CNB 失败：{result.stderr.replace(self.token, '***')[-800:]}")

    def find_release(self, tag: str) -> dict[str, Any] | None:
        """按标签查找 Release：先用标签接口，不支持时翻列表。"""
        response = self.session.get(f"{self.api}/{self.repo}/-/releases/tags/{quote(tag)}", timeout=HTTP_TIMEOUT)
        if response.status_code == 200:
            return response.json()
        for page in range(1, 11):
            response = self.session.get(f"{self.api}/{self.repo}/-/releases",
                                        params={"page": page, "page_size": 100}, timeout=HTTP_TIMEOUT)
            if response.status_code != 200:
                return None
            releases = response.json()
            if not isinstance(releases, list) or not releases:
                return None
            for release in releases:
                if release.get("tag_name") == tag:
                    return release
        return None

    def ensure_release(self, tag: str, commit: str, title: str, body: str) -> dict[str, Any]:
        """推送标签，取标签对应的 Release，没有时创建。"""
        self.push_tag(tag, commit)
        release = self.find_release(tag)
        if release is not None:
            return release
        response = self.session.post(f"{self.api}/{self.repo}/-/releases", json={
            "tag_name": tag,
            "target_commitish": commit,
            "name": title,
            "body": body,
            "draft": False,
            "prerelease": False,
            "make_latest": "false",
        }, timeout=HTTP_TIMEOUT)
        return check_response(response, f"创建 CNB Release {tag} ").json()

    def upload(self, release: dict[str, Any], path: Path) -> None:
        """申请上传地址、上传文件、确认上传；同名文件直接覆盖。"""
        size = path.stat().st_size
        response = self.session.post(f"{self.api}/{self.repo}/-/releases/{release['id']}/asset-upload-url",
                                     json={"asset_name": path.name, "overwrite": True, "size": size},
                                     timeout=HTTP_TIMEOUT)
        info = check_response(response, f"申请 CNB 上传地址 {path.name} ").json()
        with path.open("rb") as stream:
            response = requests.put(info["upload_url"], data=stream, timeout=600, headers={
                "Authorization": f"Bearer {self.token}",
                "Content-Length": str(size),
            })
        check_response(response, f"上传 {path.name} 到 CNB ")
        if info.get("verify_url"):
            check_response(self.session.post(info["verify_url"], timeout=HTTP_TIMEOUT), f"确认 CNB 上传 {path.name} ")


class NuGetPublisher:
    """推送 nupkg 到 nuget.org，等待可以下载，按 nuget.org 上的文件计算大小和哈希。"""

    def __init__(self, api_key: str | None) -> None:
        """api_key 为空时不推送，只检查已经存在的包。"""
        self.api_key = api_key
        self.session = requests.Session()
        self.session.headers["User-Agent"] = USER_AGENT

    @staticmethod
    def download_url(package_id: str, version: str) -> str:
        """nuget.org 上的 nupkg 地址。"""
        return NUGET_FLAT.format(id=package_id.lower(), version=nuget_version(version))

    def push(self, path: Path) -> None:
        """推送包；同版本已存在时跳过（nuget.org 不允许覆盖）。"""
        if not self.api_key:
            return
        result = subprocess.run(["dotnet", "nuget", "push", str(path), "--api-key", self.api_key,
                                 "--source", NUGET_SOURCE, "--skip-duplicate"], capture_output=True, text=True)
        if result.returncode != 0:
            raise StoreError(f"推送 {path.name} 到 nuget.org 失败：{(result.stdout + result.stderr).replace(self.api_key, '***')[-800:]}")

    def is_available(self, url: str) -> bool:
        """包是否已经可以下载。"""
        try:
            return self.session.head(url, allow_redirects=True, timeout=HTTP_TIMEOUT).status_code == 200
        except requests.RequestException:
            return False

    def digest(self, url: str) -> tuple[int, str]:
        """下载包，返回大小与 SHA256。"""
        sha = hashlib.sha256()
        size = 0
        with self.session.get(url, stream=True, timeout=HTTP_TIMEOUT) as response:
            check_response(response, f"下载 {url} ")
            for chunk in response.iter_content(1024 * 1024):
                sha.update(chunk)
                size += len(chunk)
        return size, sha.hexdigest()

    def wait(self, urls: list[str], timeout_minutes: float) -> set[str]:
        """轮询直到全部可以下载或超时，返回可以下载的地址。nuget.org 校验和建索引通常需要 5～20 分钟。"""
        pending = set(urls)
        ready: set[str] = set()
        deadline = time.monotonic() + timeout_minutes * 60
        while pending:
            for url in sorted(pending):
                if self.is_available(url):
                    ready.add(url)
                    log(f"  nuget.org 已可下载：{url}")
            pending -= ready
            if not pending or time.monotonic() >= deadline:
                break
            log(f"  等待 nuget.org：还有 {len(pending)} 个包")
            time.sleep(30)
        for url in sorted(pending):
            log(f"  ::warning::等待 nuget.org 超时，本次不写 nuget 来源：{url}")
        return ready


# ---------------------------------------------------------------------------
# 合成索引


@dataclass
class Options:
    """命令行参数。"""

    artifacts: Path
    store_dir: Path
    previous: Path | None
    output: Path
    publish: bool
    commit: str
    github_repo: str
    cnb_repo: str
    nuget_timeout: float
    today: str


def release_body(plugin_name: str, version: str, changelog: str) -> str:
    """Release 说明。"""
    text = f"{plugin_name} {version}\n\n{changelog}".strip()
    return text + "\n\n在 BetterGI 的插件页“商店”中安装，或下载 zip 后“从文件安装”。"


def zip_package(options: Options, built: BuiltPlugin, tag: str) -> dict[str, Any]:
    """zip 来源：有 CNB 时 CNB 为主地址、GitHub 为镜像。大小和哈希按本地文件计算（Release 不改动文件）。"""
    size, sha256 = file_digest(built.zip_path)
    github = GITHUB_DOWNLOAD.format(repo=options.github_repo, tag=tag, file=built.zip_path.name)
    if options.cnb_repo:
        cnb = CNB_DOWNLOAD.format(repo=options.cnb_repo, tag=tag, file=built.zip_path.name)
        return {"url": cnb, "mirrors": [github], "size": size, "sha256": sha256}
    return {"url": github, "size": size, "sha256": sha256}


def build_index(options: Options) -> tuple[dict[str, Any], dict[str, PluginMeta], list[str]]:
    """生成索引；发布模式下上传新版本的安装包。返回索引、商店信息和本次新增的版本说明。"""
    base, metas = load_metas(options.store_dir)
    built = load_built(options.artifacts)
    previous = read_json(options.previous) if options.previous and options.previous.is_file() else {}
    previous_plugins = {p.get("id"): p for p in previous.get("plugins", []) if isinstance(p, dict)}
    categories = base.get("categories", [])
    category_ids = {c["id"] for c in categories}

    # 1. 构建产物与商店信息对应：没有商店信息的插件不进商店
    for plugin_id in sorted(set(built) - set(metas)):
        log(f"::warning::插件 {plugin_id} 没有 store/{plugin_id}/store.json，不加入商店")
    missing = sorted(set(metas) - set(built))
    if missing:
        raise StoreError(f"store/ 下的 {', '.join(missing)} 没有对应的构建产物")

    # 2. 确定每个插件要新增的版本
    github = GitHubReleases(options.github_repo, os.environ["GITHUB_TOKEN"]) if options.publish else None
    cnb_token = os.environ.get("CNB_TOKEN") or ""
    cnb = CnbReleases(options.cnb_repo, cnb_token) if options.publish and options.cnb_repo else None
    if options.publish and options.cnb_repo and not cnb_token:
        raise StoreError("指定了 CNB 仓库但没有 CNB_TOKEN")
    nuget = NuGetPublisher(os.environ.get("NUGET_API_KEY"))

    new_entries: dict[str, dict[str, Any]] = {}
    nuget_pending: dict[str, tuple[dict[str, Any], str, BuiltPlugin]] = {}
    notes: list[str] = []
    for plugin_id in sorted(metas):
        plugin = built[plugin_id]
        meta = metas[plugin_id]
        version = plugin.version
        if parse_semver(version) is None:
            raise StoreError(f"{plugin_id} 的版本号 {version} 不是有效的语义化版本")
        old_versions = previous_plugins.get(plugin_id, {}).get("versions", [])
        if any(parse_semver(v.get("version", "")) and compare_semver(v["version"], version) == 0 for v in old_versions):
            continue
        if is_prerelease(version):
            log(f"{plugin_id} {version} 是预发布版本，不加入商店")
            continue

        # 新版本：上传 zip，推送 nupkg
        tag = f"{plugin_id}-{version}"
        changelog = meta.changelog.get(version, "")
        if not changelog:
            log(f"::warning::store/{plugin_id}/CHANGELOG.md 中没有 {version} 的更新说明")
        log(f"{plugin_id} {version}：新版本，标签 {tag}")
        if options.publish:
            body = release_body(plugin.manifest.get("name", plugin_id), version, changelog)
            title = f"{plugin.manifest.get('name', plugin_id)} {version}"
            release = github.ensure_release(tag, options.commit, title, body)  # type: ignore[union-attr]
            github.upload(release, plugin.zip_path)  # type: ignore[union-attr]
            log(f"  已上传到 GitHub Release")
            if cnb is not None:
                cnb_release = cnb.ensure_release(tag, options.commit, title, body)
                cnb.upload(cnb_release, plugin.zip_path)
                log(f"  已上传到 CNB Release")
        entry = {
            "version": version,
            "sdk_version": plugin.manifest.get("sdk_version", ""),
            "max_host_version": plugin.manifest.get("max_host_version", ""),
            "released_at": options.today,
            "changelog": changelog,
            "packages": [zip_package(options, plugin, tag)],
        }
        new_entries[plugin_id] = entry
        notes.append(f"{plugin_id} {version}")

        if plugin.nupkg_path is not None and plugin.package_id:
            if options.publish:
                if nuget.api_key:
                    nuget.push(plugin.nupkg_path)
                    log(f"  已推送 {plugin.nupkg_path.name} 到 nuget.org")
                    nuget_pending[nuget.download_url(plugin.package_id, version)] = (entry, plugin.package_id, plugin)
                else:
                    log(f"  ::warning::没有 NUGET_API_KEY，{plugin_id} {version} 不写 nuget 来源")
            else:
                # 预览：按本地包计算，发布时会按 nuget.org 上的文件重新计算
                size, sha256 = file_digest(plugin.nupkg_path)
                entry["packages"].append({"nuget": {"id": plugin.package_id}, "size": size, "sha256": sha256})

    # 3. 等 nuget.org 可以下载，按那里的文件计算哈希
    if nuget_pending:
        ready = nuget.wait(list(nuget_pending), options.nuget_timeout)
        for url in ready:
            entry, package_id, _ = nuget_pending[url]
            size, sha256 = nuget.digest(url)
            entry["packages"].append({"nuget": {"id": package_id}, "size": size, "sha256": sha256})

    # 4. 合成插件条目
    plugins: list[dict[str, Any]] = []
    for plugin_id in sorted(metas):
        plugin = built[plugin_id]
        meta = metas[plugin_id]
        manifest = plugin.manifest
        versions = [dict(v) for v in previous_plugins.get(plugin_id, {}).get("versions", [])
                    if parse_semver(v.get("version", "")) and not is_prerelease(v["version"])]
        for entry in versions:
            # 已发布版本的更新说明可以在 CHANGELOG.md 中修订
            if meta.changelog.get(entry["version"]):
                entry["changelog"] = meta.changelog[entry["version"]]
            if options.publish:
                backfill_nuget(nuget, entry, plugin.package_id)
        if plugin_id in new_entries:
            versions.append(new_entries[plugin_id])
        versions.sort(key=_VersionKey, reverse=True)
        versions = versions[:KEEP_VERSIONS]
        if not versions:
            log(f"::warning::{plugin_id} 没有可以发布的正式版本，暂不加入商店")
            continue

        data = meta.data
        unknown = [c for c in data.get("categories", []) if c not in category_ids]
        if unknown:
            raise StoreError(f"store/{plugin_id}/store.json 使用了 store.base.json 中没有的分类：{', '.join(unknown)}")
        entry: dict[str, Any] = {
            "id": plugin_id,
            "name": data.get("name") or manifest.get("name", plugin_id),
            "summary": data.get("summary") or manifest.get("description", ""),
            "authors": data.get("authors") or manifest.get("authors", []),
            "categories": data.get("categories", []),
            "homepage": data.get("homepage") or manifest.get("homepage", ""),
        }
        for name in ("icon", "cover"):
            if (meta.directory / f"{name}.png").is_file():
                entry[name] = f"{plugin_id}/{name}.png"
        screenshots = data.get("screenshots", [])
        if screenshots:
            entry["screenshots"] = [f"{plugin_id}/{s}" for s in screenshots]
        if (meta.directory / "README.md").is_file():
            entry["readme"] = f"{plugin_id}/README.md"
        entry["versions"] = versions
        plugins.append(entry)

    # 5. 按 store.base.json 的顺序排列，没列出的按标识排在后面
    order = {plugin_id: i for i, plugin_id in enumerate(base.get("plugin_order", []))}
    plugins.sort(key=lambda p: (order.get(p["id"], len(order)), p["id"]))

    index = {
        "schema_version": SCHEMA_VERSION,
        "name": base.get("name", ""),
        "updated_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "nuget_source": base.get("nuget_source", NUGET_SOURCE),
        "categories": categories,
        "plugins": plugins,
    }
    # 内容与上一次相同时沿用原来的生成时间，避免每次发布都产生只改时间的提交
    if previous and {**index, "updated_at": previous.get("updated_at")} == previous:
        index["updated_at"] = previous["updated_at"]
    return index, metas, notes


class _VersionKey:
    """按语义化版本优先级排序的键。"""

    def __init__(self, entry: dict[str, Any]) -> None:
        """entry 为版本条目。"""
        self.version = entry["version"]

    def __lt__(self, other: "_VersionKey") -> bool:
        """优先级低于另一个版本。"""
        return compare_semver(self.version, other.version) < 0


def backfill_nuget(nuget: NuGetPublisher, entry: dict[str, Any], package_id: str) -> None:
    """已发布版本还没有 nuget 来源（上次等待超时）而 nuget.org 上已经有包时补上。"""
    if not package_id or any("nuget" in p for p in entry.get("packages", [])):
        return
    url = nuget.download_url(package_id, entry["version"])
    if nuget.is_available(url):
        size, sha256 = nuget.digest(url)
        entry["packages"] = list(entry["packages"]) + [{"nuget": {"id": package_id}, "size": size, "sha256": sha256}]
        log(f"补上 {package_id} {entry['version']} 的 nuget 来源")


# ---------------------------------------------------------------------------
# 校验与输出


def is_http_url(value: Any) -> bool:
    """是否为绝对的 https 地址。"""
    return isinstance(value, str) and value.startswith("https://")


def is_relative_asset(value: Any) -> bool:
    """是否为索引目录内的相对路径。"""
    return isinstance(value, str) and value and not value.startswith(("/", "\\")) and ".." not in value.split("/") \
        and "://" not in value


def validate(index: dict[str, Any], metas: dict[str, PluginMeta]) -> list[str]:
    """按客户端的解析规则（PluginStoreIndexParser、PluginCompatibility）检查索引，返回问题列表。比客户端更严格：客户端会静默丢弃的条目这里视为错误。"""
    problems: list[str] = []
    category_ids = set()
    for category in index.get("categories", []):
        if not category.get("id") or not category.get("name") or category["id"] in category_ids:
            problems.append(f"分类 {category} 缺少标识、名称或重复")
        category_ids.add(category.get("id"))

    ids: set[str] = set()
    for plugin in index.get("plugins", []):
        pid = plugin.get("id", "")
        where = f"插件 {pid}"
        if not ID_PATTERN.match(pid) or pid in RESERVED_IDS:
            problems.append(f"{where}：标识不合法")
        if pid in ids:
            problems.append(f"{where}：标识重复")
        ids.add(pid)
        if not plugin.get("name", "").strip():
            problems.append(f"{where}：缺少名称")
        if not plugin.get("summary", "").strip():
            problems.append(f"{where}：缺少一句话说明（store.json 的 summary）")
        for category in plugin.get("categories", []):
            if category not in category_ids:
                problems.append(f"{where}：分类 {category} 未声明")
        if plugin.get("homepage") and not plugin["homepage"].startswith(("https://", "http://")):
            problems.append(f"{where}：主页必须是绝对地址")

        # 图片与说明文档：相对路径，文件存在，大小在限制内
        meta = metas.get(pid)
        assets = [(plugin.get(k), MAX_IMAGE_BYTES) for k in ("icon", "cover") if plugin.get(k)]
        assets += [(s, MAX_IMAGE_BYTES) for s in plugin.get("screenshots", [])]
        if plugin.get("readme"):
            assets.append((plugin["readme"], MAX_README_BYTES))
        if len(plugin.get("screenshots", [])) > MAX_SCREENSHOTS:
            problems.append(f"{where}：截图超过 {MAX_SCREENSHOTS} 张，客户端只显示前 {MAX_SCREENSHOTS} 张")
        for path, limit in assets:
            if not is_relative_asset(path) or meta is None:
                problems.append(f"{where}：{path} 不是商店目录内的相对路径")
                continue
            source = meta.directory / path.split("/", 1)[1]
            if not source.is_file():
                problems.append(f"{where}：没有找到 {source}")
            elif source.stat().st_size > limit:
                problems.append(f"{where}：{source.name} 超过 {limit // 1024} KB")

        # 版本
        versions = plugin.get("versions", [])
        if not versions:
            problems.append(f"{where}：没有版本")
        for i, version in enumerate(versions):
            v = version.get("version", "")
            vwhere = f"{where} {v}"
            if parse_semver(v) is None or is_prerelease(v):
                problems.append(f"{vwhere}：版本号必须是正式版的语义化版本")
                continue
            if i > 0 and parse_semver(versions[i - 1].get("version", "")) and compare_semver(versions[i - 1]["version"], v) <= 0:
                problems.append(f"{vwhere}：版本没有按从高到低排列或重复")
            sdk = version.get("sdk_version", "")
            if parse_semver(sdk) is None:
                problems.append(f"{vwhere}：sdk_version {sdk!r} 不是有效的版本号")
            elif compare_semver(sdk, MIN_SDK_VERSION) < 0:
                problems.append(f"{vwhere}：sdk_version {sdk} 低于主程序支持的最低版本 {MIN_SDK_VERSION}")
            max_host = version.get("max_host_version", "")
            if max_host and parse_semver(max_host) is None:
                problems.append(f"{vwhere}：max_host_version {max_host!r} 不是有效的版本号")
            packages = version.get("packages", [])
            if not packages:
                problems.append(f"{vwhere}：没有安装包来源")
            for package in packages:
                if ("url" in package) == ("nuget" in package):
                    problems.append(f"{vwhere}：安装包来源必须是 url 或 nuget 之一")
                if not isinstance(package.get("size"), int) or package["size"] <= 0:
                    problems.append(f"{vwhere}：安装包来源缺少 size")
                sha256, sha512 = package.get("sha256", ""), package.get("sha512", "")
                if not re.fullmatch(r"[0-9a-fA-F]{64}", sha256 or "") and not re.fullmatch(r"[0-9a-fA-F]{128}", sha512 or ""):
                    problems.append(f"{vwhere}：安装包来源缺少有效的 sha256 或 sha512")
                if "url" in package:
                    if not is_http_url(package["url"]) or not all(is_http_url(m) for m in package.get("mirrors", [])):
                        problems.append(f"{vwhere}：安装包地址必须是 https 地址")
                elif not (package.get("nuget") or {}).get("id"):
                    problems.append(f"{vwhere}：nuget 来源缺少包标识")
    return problems


def write_output(index: dict[str, Any], metas: dict[str, PluginMeta], output: Path) -> None:
    """写出 store 分支的内容：store.json 和每个插件的图片、说明文档。保留 .git，删除其余旧文件。"""
    output.mkdir(parents=True, exist_ok=True)
    for child in output.iterdir():
        if child.name == ".git":
            continue
        if child.is_dir():
            shutil.rmtree(child)
        else:
            child.unlink()

    text = json.dumps(index, ensure_ascii=False, indent=2) + "\n"
    if len(text.encode("utf-8")) > MAX_INDEX_BYTES:
        raise StoreError("store.json 超过 5 MB")
    (output / "store.json").write_text(text, encoding="utf-8", newline="\n")

    for plugin in index["plugins"]:
        meta = metas[plugin["id"]]
        target = output / plugin["id"]
        target.mkdir()
        paths = [plugin.get("icon"), plugin.get("cover"), plugin.get("readme"), *plugin.get("screenshots", [])]
        for path in filter(None, paths):
            shutil.copy2(meta.directory / path.split("/", 1)[1], target / path.split("/", 1)[1])

    (output / "README.md").write_text(
        "# BetterGI 插件商店索引\n\n"
        "本分支由 [插件商店工作流](https://github.com/babalae/bettergi-plugins/blob/main/.github/workflows/store.yml) "
        "自动生成，请不要手动修改。商店信息在 main 分支的 `store/` 目录中维护。\n",
        encoding="utf-8", newline="\n")


def write_summary(index: dict[str, Any], notes: list[str], publish: bool) -> None:
    """在 GitHub Actions 的运行摘要中列出本次结果。"""
    path = os.environ.get("GITHUB_STEP_SUMMARY")
    if not path:
        return
    lines = [f"## 插件商店索引（{'已发布' if publish else '预览，未上传'}）", ""]
    lines += [f"新增版本：{', '.join(notes)}" if notes else "没有新版本。", ""]
    lines += ["| 插件 | 最新版本 | 来源 |", "| --- | --- | --- |"]
    for plugin in index["plugins"]:
        latest = plugin["versions"][0]
        sources = " → ".join("nuget" if "nuget" in p else p["url"].split("/")[2] for p in latest["packages"])
        lines.append(f"| {plugin['name']}（`{plugin['id']}`） | {latest['version']} | {sources} |")
    with open(path, "a", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")


def main() -> int:
    """命令行入口。"""
    parser = argparse.ArgumentParser(description="生成 BetterGI 插件商店索引，发布模式下上传安装包。")
    parser.add_argument("--artifacts", type=Path, default=ROOT / "artifacts", help="构建产物目录")
    parser.add_argument("--store-dir", type=Path, default=ROOT / "store", help="商店信息目录")
    parser.add_argument("--previous", type=Path, help="上一次发布的 store.json，没有时视为首次发布")
    parser.add_argument("--output", type=Path, required=True, help="输出目录（store 分支的工作目录）")
    parser.add_argument("--publish", action="store_true", help="上传安装包并推送 NuGet 包；不加时只生成预览")
    parser.add_argument("--commit", default="", help="Release 标签指向的提交，发布时必填")
    parser.add_argument("--github-repo", default="babalae/bettergi-plugins", help="GitHub 仓库")
    parser.add_argument("--cnb-repo", default="bettergi/bettergi-plugins", help="CNB 仓库，空字符串表示不使用 CNB")
    parser.add_argument("--nuget-timeout", type=float, default=45, help="等待 nuget.org 可以下载的分钟数")
    args = parser.parse_args()

    if args.publish and (not args.commit or not os.environ.get("GITHUB_TOKEN")):
        log("::error::发布需要 --commit 和 GITHUB_TOKEN")
        return 1
    options = Options(args.artifacts, args.store_dir, args.previous, args.output, args.publish, args.commit,
                      args.github_repo, args.cnb_repo, args.nuget_timeout,
                      dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d"))
    try:
        index, metas, notes = build_index(options)
        problems = validate(index, metas)
        if problems:
            for problem in problems:
                log(f"::error::{problem}")
            return 1
        write_output(index, metas, options.output)
        write_summary(index, notes, options.publish)
    except StoreError as e:
        log(f"::error::{e}")
        return 1
    log(f"已生成 {options.output / 'store.json'}：{len(index['plugins'])} 个插件，新增 {len(notes)} 个版本")
    return 0


if __name__ == "__main__":
    sys.exit(main())
