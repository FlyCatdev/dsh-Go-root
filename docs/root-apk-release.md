# 个人 Root arm64 原包名 APK

[English](root-apk-release.en.md)

本文只适用于 **FlyCatdev/dsh-Go-root** 的个人预发布包，不是上游正式发版流程。工作流为 `.github/workflows/android-root-apk.yml`（Actions 中显示 **Android Root APK**）。

## 包与安全边界

- 使用标准入口 `tooling/build-apk.sh --no-companion --no-star -f arm64`，release 模式、仅 arm64。
- 从 `1.4.1-root.2` 起使用原包名 `io.github.ccch1mneyyy.dsh_app`，桌面名称 **DSH Go**，不再使用 `--side`。它与官方 App 的 appId 相同，因此不能并存；但个人签名与官方不同，不能原地覆盖官方安装。相同 appId 不等于相同签名。
- 不包含授权的 companion 人物包，不使用上游生产签名、Cloudflare/R2 或 beta 通道令牌，不调用正式分发脚本。
- 本任务只构建、校验并发布新 APK，**手机暂时不动**：工作流不安装、不卸载、不清数据、不迁移。未来安装后应由用户核对 root 管理器授权；可选 Root 仍须在设置中明确连接。
- 编译/CI 通过不等于 APatch、KernelSU、Magisk 真机验证通过；授权、取消、停止和进程清理仍需真机验证。

## 固定个人签名（由仓库所有者配置）

连续的个人原包名 Root 版本必须使用同一把固定个人签名密钥。此密钥/证书不是官方生产签名；本次不更换密钥或 pin，也不提供签名绕过。私钥及备份保存在仓库外，不要提交、贴入 Issue、日志或聊天。

**任何卸载之前，必须先完成安全外部备份并核验恢复方案。** 备份要移出当前 App 的私有存储、独立保管，而不只是移出 Git 仓库。 当前开发用 DSH 环境包含签名密钥、本地数据、对话、工作区和访问配置；卸载/清数据可能将它们一起删除。不要在确认这些内容可恢复前卸载原 App。此任务不执行安装、卸载或迁移，后续替换需要单独明确决定。

在仓库 **Settings → Secrets and variables → Actions** 配置：

| 类型 | 名称 | 内容 |
|---|---|---|
| Secret | `ROOT_ANDROID_KEYSTORE_BASE64` | 固定个人 keystore 的 Base64 文本 |
| Secret | `ROOT_ANDROID_STORE_PASSWORD` | keystore 密码 |
| Secret | `ROOT_ANDROID_KEY_ALIAS` | 个人签名条目的 alias |
| Secret | `ROOT_ANDROID_KEY_PASSWORD` | 该条目的密码 |
| Variable | `ROOT_ANDROID_CERT_SHA256` | 个人证书 SHA-256，64 位十六进制，不带冒号 |

这些不是上游签名资料。工作流只检查名称是否配置，不输出值；实际 keystore 在 runner 临时目录解码，Java properties 在忽略路径内生成、权限受限，结束时只清理当前运行创建的文件。只缓存经过原运行时脚本校验的下载输入，禁用 Gradle 缓存，不上传私钥或签名配置。

## 构建

1. 将审核后的 Root 改动与构建配置合入自己的 `main`，让正常 **CI** 对该次 main push 运行。
2. 源码的 `pubspec`、AppInfo 回退和指南版本跟随上游基础版本（如 `1.4.2+1`），不再为每次自动构建改源版本。CI 为 APK 分配 `X.Y.Z-root.N`，通过标准脚本的 `--build-name` 覆盖；同一基础版本的新发布必须使用更大的 `root.N`，不要覆盖旧 tag/资产。Root 构建同时传 `--dart-define=DSH_ROOT_UPDATE_CHANNEL=true`。
3. 在 Actions 选择 **Android Root APK → Run workflow → main**。`publish` 默认 **false**，只构建并保存 artifact。

也可手动运行：

```sh
gh workflow run android-root-apk.yml --ref main -f publish=false
```

构建使用 CI 对应的 Flutter 3.47.7、Node 24.22.1、JDK 17 和 Gradle 9.3.1，先按锁文件获取 Flutter 插件，真正运行 l10n/指南生成与检查，再准备标准 Gradle wrapper。完整 arm64 runtime 由 `runtime/build-runtime.sh arm64-v8a` 构建并经 `tooling/check_runtime_bundle.py arm64` 检查，随后标准 APK 入口继续执行 JNI、tawcroot 和版本检查，没有用空运行时绕过 release 检查。

GitHub runner 通过 `UBUNTU_MIRROR`、`UBUNTU_ARCHIVE_AMD64`、`UBUNTU_ARCHIVE_ARM64` 使用官方 Ubuntu 下载源，避免其到默认镜像的连接超时；固定版本、SHA-256、InRelease 签名和 deb 哈希校验不变。未设置覆盖时，本地构建仍使用原默认镜像，设备内的源配置不受影响。

versionName 为 CI 分配的基础版本加 `-root.N`，不带 `+1`；versionCode 仍由标准构建脚本按构建时钟生成，不固定成 1。工作流串行运行，不让两个 Root 构建同时发布。

artifact 名称为 **root-apk-arm64**，包含且仅包含：

- `dsh-go-X.Y.Z-root.N-arm64.apk`
- `SHA256SUMS`
- `build-metadata.json`：构建 SHA、包名/版本、ABI、APK 哈希、公开证书指纹及未做真机验证的标记
- `signing-certificate.txt`：公开证书指纹说明，不含私钥

上传前必须核实原包名 `io.github.ccch1mneyyy.dsh_app`、桌面名 **DSH Go**、`side_build=false`、预期产物版本、非占位构建号和仅 arm64 ABI。使用同一 Android SDK 自带的 Google `apksig` 验证 API（最低检查平台 21）验证 APK，要求整体校验和 v1/v2/v3 全部通过，并从验证结果取得唯一的当前签名证书 DER。程序计算其 SHA-256 与仓库变量精确比对，拒绝 Android Debug 证书；证书身份不再依赖 CLI 显示标签或语言格式。此过程只读取 APK 内公开证书，不读取签名私钥。

## 发布（显式可选）

只有明确选择 `publish=true` 才会进入单独的发布 job：

```sh
gh workflow run android-root-apk.yml --ref main -f publish=true
```

- 仍然先完成一次签名构建和校验，不自动重用另一次运行或其他提交的 APK。
- 发布 job 没有签名 secrets，只使用该仓库的 `GITHUB_TOKEN`，权限为 `contents:write` 与 `actions:read`。
- 先检查同一个构建 SHA 的 **main push CI**。在运行则限时等待；不存在、失败、取消或等待超时都会阻止发布，已生成的 artifact 保留。
- Release 必须不存在。tag 不存在时，原子创建带有本仓库、工作流运行 ID、实际构建 SHA 和个人证书指纹来源注释的 `vX.Y.Z-root.N`，而不是标记发布时最新的 main。同一运行、同一源码 SHA 和证书的来源 tag 可在失败后复用；轻量 tag、其他运行或不匹配的 tag 一律拒绝，不更新引用。
- 只创建本 fork 的 **prerelease**，显式不设为 latest；不覆盖 tag、Release 或同名资产。
- 将全部四个资产一起交给 `gh release create`：CLI 使用“创建草稿 → 上传资产 → 公开预发布”的事务，失败时尝试清理该草稿，不先公开一个空 Release。预建的来源 tag 可能留下；如果 Release 仍不存在，同一次工作流重试可以安全复用它。若已有 Release 或残留草稿，停止并提示人工检查，不覆盖或删除未知对象；已有公开版本仍须升新版本。

发布前后的校验逻辑与可测试的公开元数据处理位于 `tooling/root_apk_release.py`。本地单元测试不读取私钥、不调用真实发布接口：

```sh
python3 -m unittest discover -s tooling -p 'test_root_apk_release.py'
```

## 自有 Root 更新通道

Root 构建启用 `--dart-define=DSH_ROOT_UPDATE_CHANNEL=true`，只访问 `FlyCatdev/dsh-Go-root` 的 GitHub Releases 列表 API（包含预发布）。它按 AppVersion 数值顺序选择有效的已发布 `root.N` arm64 资产，不靠 API 排序；草稿、坏条目、非 Root 版本和不完整资产被忽略。默认非 Root 构建仍保留上游更新行为。

该通道忽略原站 mirror、feed、公共加速器和 beta 配置，不使用 `/releases/latest` 或 `latest/download/update.json`；不会把 GitHub token 或 beta token 编进 Root 更新请求。APK 的大小/摘要取 API 资产元数据；缺少摘要时仅从同一 fork、同一 tag 的 `SHA256SUMS` 获取，拿不到有效摘要就不下载。现有下载哈希、版本/包名和已安装 App 签名校验不变。旧上游缓存提示会丢弃，不清除对话、密钥或其他用户数据。

**引导升级仍需一次手动操作。** 已安装的 `root.2` 仍带旧更新源；仅改变 GitHub 发布流程不能修改已安装 APK 的编译配置。先从本 fork Releases 手动取得首个启用新通道的 APK，核对个人证书并按正常同签名更新安装；之后“检查更新”才会发现本 fork 的后续 Root 发布。已安装本 fork 原包名版本时，这不是卸载/迁移流程。

## 安装与后续更新

当前仅生成原包名 APK，**不会自动替换手机上的官方 App**。未来若决定安装，先核对 `SHA256SUMS` 和固定个人证书指纹；由于个人签名与官方不同，不能直接覆盖，必须先完成前述备份/恢复核验，再单独决定手机上的处理步骤。不要关闭或绕过 Android 签名校验。

后续我们的原包名 Root 版本保持相同 appId 与固定个人签名，可更新我们自己的原包名安装；不代表可以覆盖官方签名安装。已发布的 `v1.4.1-root.1` 并存版不会被覆盖：它的包名是 `.test`；若手机已装，它仍是独立应用，不由本次原包名 APK 更新，也不会自动迁移其数据。

启用新通道后，可在 App 内检查本 fork 的更新，也可从本 fork Releases 手动下载。旧 `root.2` 在引导升级前仍指向上游；官方不同签名的 APK 不能更新这个个人版本。所有路径都必须保持同一受信签名，不要尝试签名绕过。
