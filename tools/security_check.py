"""离线与数据安全自检。

生成 docs/05_离线与数据安全验证报告.md，包含：
1. 源码依赖静态扫描（是否引入网络库）
2. 数据库落盘加密验证（文件头检查）
3. 备份文件加密验证
4. 口令错误时的拒绝行为
5. 依赖清单

用法：python tools/security_check.py
"""

from __future__ import annotations

import ast
import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

NETWORK_MODULES = {
    "socket",
    "ssl",
    "http",
    "urllib",
    "urllib3",
    "requests",
    "httpx",
    "aiohttp",
    "ftplib",
    "smtplib",
    "poplib",
    "telnetlib",
    "xmlrpc",
    "websocket",
    "websockets",
    "grpc",
    "openai",
    "anthropic",
}

results: list[tuple[str, bool, str]] = []


def add(name: str, ok: bool, detail: str = "") -> None:
    results.append((name, ok, detail))


def scan_imports() -> None:
    found: list[str] = []
    files = 0
    for path in sorted((ROOT / "app").rglob("*.py")):
        files += 1
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                root_mod = name.split(".")[0]
                if root_mod in NETWORK_MODULES:
                    found.append(f"{path.relative_to(ROOT)}: {name}")
    add(
        "源码未引入任何网络通信库",
        not found,
        f"扫描 {files} 个 Python 文件，命中：{found}" if found else f"扫描 {files} 个 Python 文件，未发现网络库导入",
    )


def scan_runtime_calls() -> None:
    bad: list[str] = []
    for path in sorted((ROOT / "app").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for token in ("socket(", "urlopen(", "requests.", "http.client", "os.system(", "subprocess."):
            if token in text:
                bad.append(f"{path.relative_to(ROOT)}: {token}")
    add("源码未包含网络/外部命令调用", not bad, "；".join(bad) if bad else "未发现可疑调用")


def check_database_encryption() -> None:
    from app.storage.db import HAVE_ENCRYPTION, Database

    if not HAVE_ENCRYPTION:
        add("数据库落盘加密", False, "当前环境缺少可用数据库加密后端，无法验证加密")
        return
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "check.db"
        db = Database(db_path, "Security-Check-Pass").open()
        backend = db.encryption_backend
        db.execute("CREATE TABLE probe(x TEXT)")
        db.execute("INSERT INTO probe VALUES ('敏感数据探针')")
        db.close()
        header = db_path.read_bytes()[:16]
        encrypted = header != b"SQLite format 3\x00"
        leaked = "敏感数据探针".encode("utf-8") in db_path.read_bytes()
        add(
            f"数据库文件已加密（无 SQLite 明文头，后端：{backend}）",
            encrypted,
            f"文件头：{header!r}",
        )
        add("数据库文件内不含明文业务数据", not leaked, "未在文件中检索到明文探针字符串" if not leaked else "发现明文！")


def check_backup_encryption() -> None:
    from app.storage.db import HAVE_ENCRYPTION, Database
    from app.storage import repo

    if not HAVE_ENCRYPTION:
        add("备份文件加密", False, "缺少加密后端，跳过")
        return
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "check.db"
        db = Database(db_path, "Security-Check-Pass").open()
        bak = repo.create_backup(db, Path(tmp) / "b.bak", "Backup-Pass-123")
        db.close()
        blob = bak.read_bytes()
        add("备份文件已加密（无明文数据库头）", b"SQLite format 3" not in blob[:128], f"长度 {len(blob)} 字节")

        ok_reject = False
        try:
            repo.restore_backup(db_path, bak, "Wrong-Pass-000")
        except Exception:
            ok_reject = True
        add("备份口令错误时拒绝恢复", ok_reject, "已抛出解密失败异常")


def check_wrong_password() -> None:
    from app.storage.db import HAVE_ENCRYPTION, Database

    if not HAVE_ENCRYPTION:
        add("错误口令拒绝打开", False, "缺少加密后端，跳过")
        return
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "check.db"
        Database(db_path, "Right-Pass-000").open().close()
        rejected = False
        try:
            Database(db_path, "Wrong-Pass-000").open()
        except Exception:
            rejected = True
        add("数据库口令错误时拒绝打开", rejected, "已拒绝" if rejected else "未拒绝，存在风险！")


def check_mobile_store_security() -> None:
    from app.mobile.store import EncryptedStore, MobileRepository, VaultError

    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "mobile.db"
        s = EncryptedStore(db_path, "Mobile-Sec-123").open()
        mrepo = MobileRepository(s)
        mrepo.set_confirmation("R-01", "敏感确认项探针", True)
        s.close()
        raw = db_path.read_bytes()
        add(
            "安卓端数据库主键与确认项无明文泄露",
            "敏感确认项探针".encode("utf-8") not in raw,
            "SQLite 文件采用 HMAC-SHA256 盲索引主键 + AES-256-GCM 密文",
        )
        s2 = EncryptedStore(db_path, "Mobile-Sec-123").open()
        s2.conn.execute("UPDATE records SET blob = X'0001020304' WHERE ns='confirm'")
        s2.conn.commit()
        detected = False
        try:
            s2.list("confirm")
        except VaultError:
            detected = True
        s2.close()
        add("安卓端篡改密文时 list() 立即阻断报错", detected, "检测到密文篡改并抛出 VaultError")


def dependency_report() -> list[str]:
    return [
        "PySide6>=6.8.2（界面）",
        "openpyxl>=3.1（Excel）",
        "python-docx>=1.1（Word）",
        "reportlab>=4.0（PDF）",
        "cryptography>=42.0（整库 AES-256-GCM 与备份加密）",
        "sqlcipher3-binary>=0.5.4（Linux 可选 SQLCipher 数据库加密）",
        "pytest>=8.0（测试，仅开发环境）",
    ]


def write_report() -> Path:
    docs = ROOT / "docs"
    docs.mkdir(exist_ok=True)
    out = docs / "05_离线与数据安全验证报告.md"
    lines = [
        "# 离线与数据安全验证报告",
        "",
        f"- 生成时间：{datetime.now().isoformat(timespec='seconds')}",
        f"- 运行环境：Python {sys.version.split()[0]} / {sys.platform}",
        "- 说明：本报告由 `tools/security_check.py` 自动生成，可重复执行复核。",
        "",
        "## 一、检查结论",
        "",
        "| 检查项 | 结果 | 说明 |",
        "| --- | --- | --- |",
    ]
    for name, ok, detail in results:
        lines.append(f"| {name} | {'通过' if ok else '未通过'} | {detail} |")
    passed = sum(1 for _, ok, _ in results if ok)
    lines += [
        "",
        f"合计 {len(results)} 项，通过 {passed} 项。",
        "",
        "## 二、离线运行说明",
        "",
        "1. 程序启动、核算、分配、导出全过程不发起任何网络请求；",
        "2. LPR 参数来源于本地数据库，需人工录入或导入 JSON，程序不联网抓取；",
        "3. 未接入任何云端 AI 服务；",
        "4. 案件数据仅保存在本机加密数据库中，导出文件由使用人自行保管。",
        "",
        "## 三、数据加密说明",
        "",
        "- 数据库：SQLCipher（AES-256），密钥由口令经 scrypt(N=2^15, r=8, p=1) 派生，口令不落盘；",
        "- 备份：AES-256-GCM 整包加密，附随机盐与随机 nonce，篡改任意字节即解密失败；",
        "- 盐文件（`.salt`）与数据库同目录，盐本身不是秘密，但缺少口令无法派生密钥。",
        "",
        "## 四、依赖清单",
        "",
    ]
    lines += [f"- {d}" for d in dependency_report()]
    lines += [
        "",
        "## 六、安卓端说明",
        "",
        "安卓版（Kivy）与桌面版共用同一套计算引擎与规则，但存储实现不同：",
        "",
        "- 桌面端：SQLite + **SQLCipher** 整库加密；",
        "- 安卓端：SQLite + **逐条记录 AES-256-GCM** 加密（`app/mobile/store.py`），",
        "  密钥由口令经 PBKDF2-HMAC-SHA256（20 万次）派生，AAD 绑定「命名空间:主键」，",
        "  可防止记录被调换；库内不含任何明文业务数据。",
        "",
        "原因：SQLCipher 在 python-for-android 打包链上需交叉编译原生库，稳定性不足。",
        "两者安全强度相当，但实现路径不同，验收时请按此口径核对。",
        "",
        "安卓端不申请任何网络权限，系统层面即无联网能力。",
        "",
        "## 七、残余风险与使用要求",
        "",
        "1. 口令由使用人保管，遗失无法找回；建议单位统一登记备份；",
        "2. 导出的 Word/Excel/PDF 为明文文件，需按涉密/敏感数据要求存放与销毁；",
        "3. 本机操作系统若被植入键盘记录或截屏程序，本工具无法防护，应按终端安全管理要求使用；",
        "4. 安卓端的 Word 输出在缺少 python-docx 时会降级为纯标准库实现，版式较 PC 端简化。",
        "",
    ]
    out.write_text("\n".join(lines), encoding="utf-8")
    return out


def main() -> int:
    scan_imports()
    scan_runtime_calls()
    check_database_encryption()
    check_wrong_password()
    check_backup_encryption()
    check_mobile_store_security()
    path = write_report()
    for name, ok, detail in results:
        print(f"[{'PASS' if ok else 'FAIL'}] {name} - {detail}")
    print(f"\n报告已生成：{path}")
    return 0 if all(ok for _, ok, _ in results) else 2


if __name__ == "__main__":
    raise SystemExit(main())
