# 交付说明（第二阶段：执行标的物、多被执行人责任与复核阻断强化）

## 1. 当前状态（重要）

| 项目 | 状态 |
| --- | --- |
| 代码开发 | 已完成，位于独立分支 `feat/assets-liability-v2` |
| 本地提交 SHA | `019e591ac7c774f85cccf8eb40fdf15d4f173a6b` |
| 基线提交 | `15cb9cd`（由 PR #1 分支 `feat/android-mobile-first-v1` 的源码包重建，内容对应上游 `73a8e06c140ead7ed339d62b3675d77e44433cc0`） |
| 推送到 GitHub | **未完成**：本机无 GitHub 凭据（`gh` 未登录、无 token/SSH key），且当前网络阻断 `github.com`（`api.github.com` 可达但需要认证） |
| 创建 / 更新 PR | **未完成**（依赖推送）；**未合并 main、未发布正式版本** |
| 自动化测试 | 168 passed, 2 skipped（跳过项均为需要 PySide6 的桌面用例），见 `pytest-summary.txt` |
| 桌面 Kivy 界面冒烟 | 通过（`UI_SMOKE_OK`），见 `ui-smoke-output.txt`；**不等同于真机验收** |
| Android APK 构建 | **未构建**（本机无 JDK/Android SDK/Buildozer，且无法推送触发 Actions）；待 CI 验证 |
| Android 真机验收 | **全部「未验证」**（无真机/模拟器），清单见仓库 `docs/08_第二阶段专项开发报告.md` 第七节 |
| 合并 main / 发布正式版 | 均未做，等待人工审查 |

## 2. 本目录文件

| 文件 | 说明 |
| --- | --- |
| `jishuanqi-feat-assets-liability-v2.bundle` | Git bundle，含 `feat/android-mobile-first-v1`（基线重建提交）与 `feat/assets-liability-v2`（本阶段提交）两个分支 |
| `feat-assets-liability-v2.patch` | 相对基线的完整补丁（37 files changed, 6262 insertions(+), 228 deletions(-)，新增 6 个文件） |
| `pytest-summary.txt` | 最终全量测试输出（`pytest -k "not test_ui_logic"` → 168 passed, 2 skipped） |
| `ui-smoke-output.txt` | 桌面真实 Kivy App 的新增交互冒烟输出（候选案件 → 标的物 → 优先权 → 责任关系 → 规则确认 → 正式导出） |

仓库内交付文档：`docs/08_第二阶段专项开发报告.md`（修改文件清单、数据模型、分配算法、复核阻断、测试报告、构建结果、真机记录、未解决问题、PR 信息）。

## 3. 恢复推送并创建 PR 的步骤

方式 A：使用本 bundle（保留完整两次提交）

```bash
git clone -b feat/assets-liability-v2 jishuanqi-feat-assets-liability-v2.bundle jishuanqi
cd jishuanqi
git remote add origin https://github.com/violetz10032/jishuanqi.git
# 可选：把基线提交替换为真实上游提交（内容一致）：
#   git rebase --onto 73a8e06c140ead7ed339d62b3675d77e44433cc0 15cb9cd feat/assets-liability-v2
git push -u origin feat/assets-liability-v2
gh pr create --base main --head feat/assets-liability-v2 --draft \
  --title "feat(assets): 执行标的物、多被执行人责任与复核阻断强化（第二阶段）" \
  --body-file docs/08_第二阶段专项开发报告.md
```

方式 B：在已有克隆上应用补丁

```bash
git checkout -b feat/assets-liability-v2 73a8e06c140ead7ed339d62b3675d77e44433cc0
git apply --check feat-assets-liability-v2.patch   # 已在基线内容上验证可应用
git am < feat-assets-liability-v2.patch   # 或 git apply 后自行提交
```

推送后 CI（`.github/workflows/android.yml`，`feat/**` 分支触发）会自动跑测试并构建 Debug APK；测试依赖已补 `pypdf`。
