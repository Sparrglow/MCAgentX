# MCAgentX

MCAgentX 是一个面向 Minecraft 服务器的智能体（Agent）管理平台：Shell 桌面应用（pywebview）驱动「实例域 → PaperMC/JDK → AIWorldBridge 桥 → Agent 运行时」全链路，支持自然语言下达游戏内任务（建造 / 收集 / 探索 / 交互）。

**版本**：3.0.0 ｜ **发布者**：Sparrglow

## 目录结构（分层发布包）

```
MCAgentX/
├─ runtime/   Python 3.12（embeddable）+ Temurin JRE 17 + Python 依赖（年更级）
├─ app/       应用代码 + 前端界面 + 版本/品牌资源（5-15MB 增量，更新源只动这一层）
├─ server/    Paper 1.20.1 服务端 + AIWorldBridge 桥插件 + Multiverse-Core 多世界插件
├─ manifest.json    版本信息与三层 SHA256 校验
├─ 启动.bat         双击便携启动（默认 127.0.0.1:9000 打开 Shell 窗口）
└─ make-shortcut.ps1  桌面快捷方式生成模板
```

## 快速开始

方式一（推荐）：下载安装器 `MCAgentX-Setup-3.0.0.exe`（见 Releases），管理员运行后按向导完成安装。

方式二（便携）：解压本包到任意目录 → 双击 `启动.bat`。

首次启动进入向导：
1. 依赖检查（Python/JRE 已内置，无需预装）
2. API Key 配置 → 3. 服务器配置 → 4. 开服（MC 1.20.1 客户端连接，默认端口 25565）→ 5. Agent 自然语言入口

## 系统要求

- Windows 10/11 x64
- Minecraft Java 版 1.20.1 客户端 + 正版账号
- 首次配置需联网（API Key 填写）

## 数据与存档

- 运行数据与地图存档保存在用户侧 `%LOCALAPPDATA%\MCAgentX`（安装目录为 Program Files 只读，不受影响）
- 卸载时询问「保留/删除存档」，默认保留
- 更新/回滚机制永不触碰存档（仅替换 app 层）

## 更新机制

- 应用内「设置 → 关于与更新 → 检查更新」：从本仓库 GitHub Releases 获取新版本
- Release 资产约定：
  - `mcagentx-app-<version>.zip`（zip 根 = app 层内容）
  - `mcagentx-app-<version>.sha256`（zip 的 SHA256 明文，校验失败拒绝应用）
- 应用更新为 app 层原子替换 + 保留上一版 `app.bak` 可回滚；runtime/server 层仅提示手动更新引导，永不自动覆盖

## 安全说明

- 服务端口：8080/8081（桥）、9001/9002（实例/Agent API）仅绑定 127.0.0.1；对外仅 9000（默认回环）
- 插件桥 token：发布包不含任何内置密钥，插件首次运行自动生成，本地回环免鉴权
- 开机自启：默认关闭，由应用内设置开关控制（HKCU）

## 发布流程（维护者）

```powershell
# 1. 更新代码后重构建三层发布包（零联网，缓存缺失即失败）
.\Minecraft-Agent-Platform\tools\build.ps1 build
# 2. 编译安装器
C:\...\ISCC.exe Minecraft-Agent-Platform\tools\installer.iss
# 3. 打便携包 build\MCAgentX-便携-<version>.zip
# 4. 发布 GitHub Release：附 mcagentx-app-<version>.zip + .sha256
```

## 依赖与合规

- 壳窗口：pywebview（BSD）｜ 安装器：Inno Setup 6（MIT）｜ 默认图标：Minecraft 红色染色玻璃（游戏资产，个人项目展示用）
- 本仓库仅含可直接交付/安装的分发产物，不含 API Key 等任何密钥