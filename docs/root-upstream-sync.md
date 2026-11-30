# 个人 Root fork 的上游同步

[English](root-upstream-sync.en.md)

仅用于 `FlyCatdev/dsh-Go-root`，上游固定为 `ccch1mneyyy/dsh-Go` 的 `main`。这不是向上游提交 PR，也不改手机。

## 触发与权限

`Root upstream sync` 在本 fork 默认 `main` 每小时第 17 分钟检查，也可手动运行。GitHub 定时任务可能延迟或停用，不是精确定时服务；公开仓库长期无活动时需留意 Actions 状态。

任务只使用本次运行的 `GITHUB_TOKEN`，权限为 `contents:write` 和 `actions:write`，不保存凭据。不复制手机登录的 OAuth/PAT，不注入签名 secrets，不执行候选分支的脚本、测试、生成器或构建。实际候选 CI 在另一个只读任务中运行。

## 同步步骤

1. 固定可信工作流 checkout SHA、当前个人 `main` SHA 和上游 `main` SHA。若本 fork `main` 已在任务启动后改变，停止，等待下次检查。
2. 若上游已是个人 `main` 的祖先，不再制造提交；仍核对本次 main 的 CI 和发布运行，补上此前中断而遗漏的 CI 或 APK dispatch。考虑更新的上游之前，也先恢复已通过 main CI 的当前源码缺失的 APK 请求。
3. 否则只在自动创建的临时 worktree 里，用 Git 合并固定的上游提交。
4. 明确保留本 fork 的 `.github/workflows/`、Root 发布/证书验证工具和本同步工具/说明，与上游的这些路径不同是本 fork 的控制策略。其余合并冲突一律停止，不使用全局 `--ours`，不删 Root 代码来凑通过。
5. 检查已有 Root 后端、真实 UID 0 守卫、按执行身份区分的确认、Dart 入口和聚焦测试的源码契约。此检查只是早期拒绝，不取代真实 CI。
6. 发布 `automation/root-upstream-candidate-<个人基线短SHA>-<上游短SHA>`。已有同名分支必须具有相同的完整父提交、同步消息及受保护内容，绝不强推覆盖。
7. 显式 dispatch 候选 CI，核对本仓库、指定 CI 工作流、精确 SHA、分支与事件；成功后重新比较个人 main 基线，再执行服务器限制为非强制快进的 main 更新。REST 不提供 expected-old-SHA 字段，不把此过程描述成强制改写历史。
8. 显式 dispatch 或复用相同 SHA 的 main CI 并等待成功，再按实际源码 SHA 的规范运行标题复用或显式 dispatch `publish:true` 的 APK 工作流，不仅依赖隐式 `workflow_run`。调度时同时传入公开的预期源码 SHA；main 发生变化则在编译/签名前拒绝。仅编译运行不能冒充发布运行；APK 工作流继续负责独立签名与发布，本同步器不取得签名材料。同步成功若显示 APK 仍排队/运行中，只代表已协调请求，不代表安装包已经发布。

GitHub 会抑制 `GITHUB_TOKEN` 推送触发的普通 push 工作流，因此这里必须显式 `workflow_dispatch`。main 的发布门禁仅可接受指定 CI 工作流上同 SHA、main 的成功 `push` 或 `workflow_dispatch`，不能用其他 PR/分支/工作流的绿灯代替。

## 失败、恢复与版本

- 晋级前的候选失败、Root 契约变化、依赖/SDK 不兼容、权限不足或超时均停止，不移动 main。晋级后的 main CI/APK 失败停止发布并保留结果；不绕过检查或自动扩大凭据权限。候选和 CI 记录保留，供人工检查。
- 候选 CI、main CI 与异步调度发现共用一次截止预算，不为每个阶段重新延长。到期停止后，下次检查从当前 main 的已确认状态恢复；同步器不驻留等待 APK 编译完成。已发布同源码的事件/显式请求都会去重，仅编译模式仍可手动使用。
- 不自动反复重跑失败 CI。先人工检查/修复或在 GitHub 重跑该 CI；之后再次手动同步或等待下次检查。现有排队/运行中/成功的同 SHA CI 会复用，不重复 dispatch。
- 校验后 main 若已被其他任务推进，不覆盖它。下次检查基于新 main 重新生成候选。
- 只处理源码合并，不修改或自动递增源版本，不运行版本/文案生成器。源版本沿用上游基础版本；Root 安装包版本由个人构建流程单独生成。版本字段及任何意外冲突需人工处理，不能把整份 pubspec 选成 ours 而丢失上游依赖。
- GitHub 可能拒绝含工作流变更的引用推送；遇到拒绝就停止，不复制 OAuth/PAT 试图绕过。保留本 fork 工作流并不意味着可以绕过服务端权限。
- 新增工作流必须先存在于默认 main，GitHub 才接受其手动 dispatch。初始化合入与第一次手动运行应核对 summary、候选来源及精确 CI 记录。

## 自有 App 更新源

自有 Root 更新源由独立发布流程维护。Root prerelease 不在 `releases/latest` 中；不能只改 repo 名而继续依赖 latest。自有渠道不得回退上游官方不同签名安装包，并应按有效 Root 版本而不是上传时间排序，避免较老构建排队后发布导致降级。APK 仍须核对包名、哈希和固定个人证书；本同步器不执行安装、卸载、数据迁移或真机 Root 验证。
