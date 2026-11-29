# 个人 Root arm64 测试 APK

[English](root-apk-release.en.md)

本文只适用于 **FlyCatdev/dsh-Go-root** 的个人预发布包，不是上游正式发版流程。工作流为 `.github/workflows/android-root-apk.yml`（Actions 中显示 **Android Root APK**）。

## 包与安全边界

- 使用标准入口 `tooling/build-apk.sh --side --no-companion -f arm64`，release 模式、仅 arm64。
- 包名为 `io.github.ccch1mneyyy.dsh_app.test`，桌面名称 **DSH Go 测试**，与原 App 并存且数据独立，不覆盖原 App，也不会自动导入其对话和配置。
- 不包含授权的 companion 人物包，不使用上游生产签名、Cloudflare/R2 或 beta 通道令牌，不调用正式分发脚本。
- 可选 Root 必须由用户在设置中明确连接、由 root 管理器授权。安装成独立包后需要对它单独授权；已有原 App 的授权不等于新包已获授权。
- 编译/CI 通过不等于 APatch、KernelSU、Magisk 真机验证通过；授权、取消、停止和进程清理仍需真机验证。

## 固定个人签名（由仓库所有者配置）

连续版本必须使用同一把个人签名密钥。私钥及备份保存在仓库外，不要提交、贴入 Issue、日志或聊天。丢失或更换密钥通常无法直接覆盖安装旧测试包；卸载会丢失它自己的数据。 如果设备已经安装了同包名、不同签名的其他测试包，也不能直接覆盖；先备份其数据，再由用户决定如何处理，工作流不会自动卸载。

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
2. 源版本必须为 `X.Y.Z-root.N+1`，如 `1.4.1-root.1+1`。先修改源版本和双语指南 README，再运行项目生成器；不要手改生成结果。每次发布升 `root.N`，不要覆盖同一个版本。
3. 在 Actions 选择 **Android Root APK → Run workflow → main**。`publish` 默认 **false**，只构建并保存 artifact。

也可手动运行：

```sh
gh workflow run android-root-apk.yml --ref main -f publish=false
```

构建使用 CI 对应的 Flutter 3.47.7、Node 24.22.1、JDK 17 和 Gradle 9.3.1，先按锁文件获取 Flutter 插件，真正运行 l10n/指南生成与检查，再准备标准 Gradle wrapper。完整 arm64 runtime 由 `runtime/build-runtime.sh arm64-v8a` 构建并经 `tooling/check_runtime_bundle.py arm64` 检查，随后标准 APK 入口继续执行 JNI、tawcroot 和版本检查，没有用空运行时绕过 release 检查。

GitHub runner 通过 `UBUNTU_MIRROR`、`UBUNTU_ARCHIVE_AMD64`、`UBUNTU_ARCHIVE_ARM64` 使用官方 Ubuntu 下载源，避免其到默认镜像的连接超时；固定版本、SHA-256、InRelease 签名和 deb 哈希校验不变。未设置覆盖时，本地构建仍使用原默认镜像，设备内的源配置不受影响。

versionName 取源版本，不带 `+1`；versionCode 由标准构建脚本按构建时钟生成，不固定成 1。工作流串行运行，不让两个 Root 构建同时发布。

artifact 名称为 **root-apk-arm64**，包含且仅包含：

- `dsh-go-X.Y.Z-root.N-arm64.apk`
- `SHA256SUMS`
- `build-metadata.json`：构建 SHA、包名/版本、ABI、APK 哈希、公开证书指纹及未做真机验证的标记
- `signing-certificate.txt`：公开证书指纹说明，不含私钥

上传前必须核实 `.test` 包名、测试桌面名、源版本、非占位构建号和仅 arm64 ABI。使用同一 Android SDK 自带的 Google `apksig` 验证 API（最低检查平台 21）验证 APK，要求整体校验和 v1/v2/v3 全部通过，并从验证结果取得唯一的当前签名证书 DER。程序计算其 SHA-256 与仓库变量精确比对，拒绝 Android Debug 证书；证书身份不再依赖 CLI 显示标签或语言格式。此过程只读取 APK 内公开证书，不读取签名私钥。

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

## 安装与后续更新

从本 fork 的 Releases 下载 Root APK，核对 `SHA256SUMS` 和个人证书指纹后，手动安装/更新测试包。后续 Root 版本保持相同包名和个人签名，正常覆盖测试包并保留其数据。

**测试包内的现有更新器仍指向上游。** 它可能下载上游正式 APK，后者安装为原 App，而不是更新 Root 测试包。本次没有更改更新源；Root 测试包请始终从本 fork Releases 手动更新，不要误以为上游更新器管理了这个个人分支。
