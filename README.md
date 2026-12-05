# mcpackup —— Minecraft 整合包客户端更新器

一个给普通玩家用的 Minecraft 整合包更新工具，优先适配 **美西螈启动器（Axolotl Launcher）**，也支持任意标准游戏目录。

它的目标很具体：

- 你从 CurseForge / Modrinth 下载了一个优化底包，又自己加了一些 mod、改过配置；
- 服务器每季度随 Minecraft 小版本更新，你的客户端也要跟着换；
- 你不想每次重新下载整合包、重装 mod、重调配置；
- 你还有一些只在 GitHub Releases 发布的 mod，希望也能一起更新。

`mcpackup` 会读取你的实例、识别底包来源、对比新旧整合包，生成一份**可审阅的升级计划**，然后自动备份并应用更新；你的**自加 mod、改过的配置、个人游戏设置会被保留**。

> 本项目不重新分发任何 mod 文件，所有下载都来自 Modrinth / CurseForge / GitHub 官方源或你本地提供的整合包文件。

### 与 packwiz 的关系

选型阶段我们确认 [packwiz](https://github.com/packwiz/packwiz) 是生态最成熟、最适合作为参考的项目，并复用了它「清单驱动 + 增量同步」的核心思想。但 packwiz 官方没有提供可直接下载的二进制，安装需要 Go 环境；对普通玩家来说门槛太高。因此 mcpackup 选择直接读取 Modrinth `.mrpack` 与 CurseForge 整合包这两个标准格式，用 Python 实现了独立的特化客户端——你不必安装 packwiz、Go 或任何额外工具。

---

## 功能

- **实例自动发现**：读取 Axolotl（美西螈启动器）的 SQLite 数据库，列出实例及其 MC 版本、加载器、整合包来源（Modrinth / CurseForge 项目与版本）。
- **多种更新源**：
  - Modrinth 整合包项目（按 project slug/id 自动选择适配当前 MC + loader 的最新版本）
  - CurseForge 整合包项目（需要免费 API Key）
  - 本地 `.mrpack` / CurseForge `.zip`
  - 整合包下载直链
- **三方合并**：基线（旧版整合包）↔ 目标（新版整合包）↔ 本地实例，按文件/按 key 合并：
  - `options.txt`、`.properties`、`.json` 支持键级三方合并；
  - 玩家改过的配置默认保留；
  - 包内新增/更新的配置会自动同步；
  - `config/`、`defaultconfigs/`、`kubejs/`、`resourcepacks/`、`shaderpacks/`、`mods/` 都在同步范围。
- **自加 mod 保护**：新包中不存在的本地 mod 一律保留，并报告出来。
- **GitHub-only mod**：按仓库 + Release 资产正则检查更新，支持 MC 版本正则过滤、预发布开关、GITHUB_TOKEN。
- **自动备份 / 一键回滚**：每次应用前备份 mods/config/options **以及 Axolotl 数据库和 baseline 状态**，失败自动回滚；回滚会恢复文件、数据库版本和 baseline，保持强一致。
- **CLI + 本地网页界面**：命令行适合自动化，网页界面适合日常点选。
- **零第三方运行时依赖**：只需要 Python 3.11+。

---

## 快速开始（Windows）

### 1. 安装 Python

从 <https://www.python.org/downloads/> 安装 Python 3.11 或更高版本。安装时勾选 **Add Python to PATH**。

在项目目录打开 PowerShell：

```powershell
cd D:\path\to\VMversion-tool
python -m mcpackup --help
```

### 2. 启动网页界面

直接双击项目根目录的 **`启动更新器.bat`**，或者在 PowerShell 中运行：

```powershell
python -m mcpackup web
```

浏览器会自动打开 `http://127.0.0.1:8765/`。如果端口被占用，工具会自动选择可用端口（页面会打印实际地址）。

### 3. 使用流程

1. **实例**：页面会自动列出美西螈启动器的实例。如果没有，点击「手动添加游戏目录」，选择实例的 `.minecraft` 目录。
2. **检查更新**：
   - 来源选「自动」时，工具会用 Axolotl 记录的整合包 project/version 检查最新版；
   - 如果识别不到，选择「Modrinth 项目」或「CurseForge 项目」，输入项目 slug/ID，或直接选择「本地整合包文件」。
3. 点击「生成升级计划」，检查：
   - 哪些 mod 会更新/新增/删除；
   - 哪些配置会合并/保留；
   - 是否有警告（MC 版本不一致、重复 mod 等）。
4. 点击「执行更新」。工具会先备份，再下载并应用。
5. 如果出现问题，到「备份 / 回滚」页面选择更新前的备份，一键回滚。

> 更新前请**先关闭美西螈启动器**，否则会提示「检测到启动器正在运行」。

---

## 命令行用法

```bash
# 列出 Axolotl 实例
python -m mcpackup instances

# 扫描实例内容（mod 数量、config 列表）
python -m mcpackup scan "我的整合包"

# 只生成计划，不执行
python -m mcpackup plan "我的整合包" --source auto

# 从本地整合包文件生成计划
python -m mcpackup plan "我的整合包" --source file --file D:\Downloads\new-pack.mrpack

# 执行更新（会先展示计划并要求确认）
python -m mcpackup update "我的整合包" --yes

# 只检查不执行
python -m mcpackup update "我的整合包" --dry-run

# 更新 GitHub-only mod
python -m mcpackup github list "我的整合包"
python -m mcpackup github scan "我的整合包"                 # 从本地 jar 元数据自动发现 GitHub 仓库
python -m mcpackup github scan "我的整合包" --add           # 自动发现并加入配置
python -m mcpackup github add "我的整合包" owner/repo --match "mods/mymod-*.jar" --asset-regex "\.jar$"
python -m mcpackup github check "我的整合包"
python -m mcpackup github update "我的整合包" --yes

# 备份与回滚
python -m mcpackup backup "我的整合包" --note "升级前手动备份"
python -m mcpackup backups "我的整合包"
python -m mcpackup rollback "我的整合包" --yes

# 配置
python -m mcpackup config show
python -m mcpackup config set curseforge_api_key "你的 Key"
python -m mcpackup config set github_token "ghp_xxx"
```

### 更新源参数

| 参数 | 说明 |
|---|---|
| `--source auto` | 使用实例记录的整合包来源（推荐，Axolotl 安装的整合包） |
| `--source modrinth --project <slug/id>` | 从 Modrinth 项目查找最新版本 |
| `--source curseforge --project <数字ID>` | 从 CurseForge 项目查找最新文件（需 API Key） |
| `--source file --file <路径>` | 使用本地 `.mrpack` / `.zip` |
| `--source url --url <直链>` | 从下载直链获取 |
| `--version-id` | 指定 Modrinth 版本 ID |
| `--file-id` | 指定 CurseForge 文件 ID |
| `--mc` / `--loader` | 指定目标 MC 版本 / 加载器（默认沿用实例） |
| `--beta` / `--alpha` | 允许 beta / alpha 版本（默认只使用 release） |

### 实例标识

`<instance>` 可以是：

- Axolotl 实例 id（UUID）
- 实例名称（如「我的整合包」）
- 实例的游戏目录路径（如 `D:\Games\MyPack\.minecraft`）

---

## 它是怎么做到的

### 三方合并

对于每个文件，工具有三份内容：

| 来源 | 含义 |
|---|---|
| **baseline** | 你当前实例对应的原始整合包版本（旧包） |
| **target** | 新版本整合包 |
| **local** | 你实例里现在的文件 |

合并规则：

- 本地文件 == baseline：说明你没改过 → 采用 target（包更新生效）
- 本地文件 != baseline：说明你改过 → 保留本地（个人设置不丢）
- target == baseline：包没改这个文件 → 保留本地
- 双方都改：`options.txt` / `.properties` / `.json` 按 key 级三方合并；其他文件默认保留本地并列入报告

这样就能做到「包内默认同步 + 玩家个人修改保留」。

### baseline 从哪里来

1. 首次更新时，如果实例是 Axolotl 从 Modrinth 安装的，工具会读取 `instance_links` 中的 `modrinth_project_id` / `modrinth_version_id`，下载对应版本的 `.mrpack` 作为 baseline；
2. 如果不是 Axolotl 安装的，或来源未知，工具会进入**保守模式**：所有已存在的 config/options 都视为「可能被玩家修改过」，默认不覆盖；mod 仍按文件名和 hash 更新。
3. 每次更新成功后，工具会把目标包记录为下一次的 baseline。

> 建议：如果是手动导入的整合包，首次使用时在「检查更新」里选择你当前版本的整合包文件（旧包），这样能得到最精确的三方合并。

### 自动切换实例版本

美西螈启动器的实例 MC 版本、loader 版本记录在它的 SQLite 数据库（`app.db`）中。当目标整合包的 MC/loader 与当前实例不同时：

- CLI 默认会尝试更新数据库中的 `instance_content_sets` 与 `instance_loader_components`（**实验性**，更新前自动备份 `app.db`）；
- 网页界面有「同时切换启动器实例版本」勾选项，默认开启；
- 如果失败，工具会回滚文件并恢复数据库备份；
- 也可以加 `--no-update-launcher-version` 只更新文件，稍后在启动器里手动切换版本。

> 该功能依赖 Axolotl 数据库结构，已在 Axolotl 的 schema 上适配；如果启动器大版本更新导致表结构变化，工具会报告警告而不是静默破坏。

---

## GitHub-only mod 配置

在网页「GitHub Mod」页面，或 CLI（`github scan` 会读取 `fabric.mod.json` / `mods.toml` 里的仓库地址，自动生成候选）：

```bash
python -m mcpackup github add "我的整合包" owner/my-mod \
  --match "mods/my-mod-*.jar" \
  --asset-regex "my-mod-(?P<version>[0-9.]+)\.jar$" \
  --mc-version-regex "(?P<mc>1\.[0-9]+(?:\.[0-9]+)?)"
```

字段说明：

| 字段 | 说明 |
|---|---|
| `repo` | `owner/repo` |
| `match` | 本地文件 glob，用于找到要替换的 jar |
| `asset_regex` | Release 资产名正则；默认 `\.jar$`，会自动排除 `-sources.jar`、`-dev.jar`、`-api.jar` 等 |
| `mc_version_regex` | 从资产名/tag/Release 名提取 MC 版本的正则；如果匹配到但与目标 MC 不一致会跳过 |
| `prerelease` | 是否接受预发布版本（默认 false） |

注意事项：

- 只支持 **GitHub Releases** 里的资产；只有 tag / GitHub Actions Artifacts 的仓库无法匿名自动更新。
- 未认证 GitHub API 限流为 60 次/小时；mod 多时请申请一个只读 `GITHUB_TOKEN`。
- 更新 GitHub mod 前也会自动备份。

---

## 支持的文件格式

### Modrinth `.mrpack`

读取 `modrinth.index.json`：

- `files[]` 中的 `path`、`hashes`、`downloads`、`env`；
- `dependencies.minecraft` 与 `fabric-loader` / `quilt-loader` / `forge` / `neoforge`；
- `overrides/`、`client-overrides/`、`server-overrides/`。

### CurseForge 整合包 `.zip`

读取 `manifest.json`：

- `minecraft.version`、`minecraft.modLoaders`；
- `files[]` 中的 `projectID` / `fileID`；
- 优先从 `minecraftinstance.json`（CurseForge App 导出）读取文件名、下载地址与哈希；
- 没有 `minecraftinstance.json` 时，需要 CurseForge API Key 解析每个文件。

### 本地实例

按文件系统扫描，忽略：

- `saves/`、`screenshots/`、`logs/`、`crash-reports/`、`backups/`
- `versions/`、`libraries/`、`assets/`、`downloads/`
- `.mcpackup/`、隐藏文件、临时文件

同步范围：

- `mods/`、`config/`、`defaultconfigs/`、`kubejs/`、`scripts/`
- `resourcepacks/`、`shaderpacks/`、`datapacks/`
- `options.txt`、`optionsof.txt`、`servers.dat`

---

## 配置

配置文件默认位于：

- Windows：`%APPDATA%\mcpackup\config.json`
- macOS：`~/Library/Application Support/mcpackup/config.json`
- Linux：`~/.config/mcpackup/config.json`

也可以通过环境变量 `MCPACKUP_HOME` 指定。

| 配置项 | 默认 | 说明 |
|---|---|---|
| `curseforge_api_key` | 空 | CurseForge API Key（免费申请：<https://console.curseforge.com/>） |
| `github_token` | 空 | GitHub Token（只读 public_repo 即可） |
| `download_concurrency` | 4 | 下载并发数 |
| `keep_backups` | 10 | 保留最近多少个备份 |
| `options_keep` | `[]` | options.txt 中永远保留本地的键 |
| `options_force` | `[]` | options.txt 中强制使用包内值的键 |
| `ignored_dirs` | 见源码 | 扫描时忽略的目录 |

---

## 常见问题

**Q：提示找不到 Axolotl 实例？**
A：确认 `%APPDATA%\red.ghs.axolotl` 存在；如果启动器改过实例目录，可在页面手动添加游戏目录，或用 `--data-dir` 指定启动器数据目录。

**Q：更新后启动器里显示的还是旧版本 mod？**
A：工具会更新实例文件和启动器数据库里的版本号，但启动器的「内容」列表可能缓存旧状态。先启动一次游戏，启动器通常会重新核对文件；如果仍有异常，用「备份 / 回滚」恢复。

**Q：更新后游戏崩溃？**
A：先回滚；然后检查计划里的「保留(已改)」和重复 mod 警告。常见原因是本地自加 mod 与新包里的同名 mod 重复，或某个 mod 尚不支持新 MC 版本。

**Q：为什么某些 mod 没有更新？**
A：可能该 mod 在新 MC 版本下没有 release 版本（工具默认不用 beta/alpha），或它没有标准更新源（如 GitHub-only 但未配置规则）。看计划里的警告和「保留」项。

**Q：跨 MC 大版本能自动升级吗？**
A：工具会尝试按新包清单替换 mod、切换实例版本；但 mod 兼容性无法仅靠 MC 版本判断。建议先看 `plan` 输出，并在测试实例上验证后再正式使用。

**Q：会删除我的存档吗？**
A：不会。`saves/`、`screenshots/` 等目录永远不参与同步和删除。删除操作只针对「旧版整合包里有、新版没有、且本地未修改」的包内文件。

**Q：支持正版/离线账户吗？**
A：工具不涉及登录，只操作实例文件，和账户类型无关。

---

## 开发与测试

项目为纯 Python 标准库实现：

```bash
python -m compileall -q mcpackup
python -m unittest discover -s tests -v
```

当前测试覆盖：

- `.mrpack` / CurseForge 包解析
- `options.txt`、`.properties`、JSON 三方合并
- 升级计划生成（新增/更新/删除/保留/冲突）
- 完整 apply → backup → rollback 流程
- Axolotl SQLite 实例读取

---

## 打包 Windows exe（可选）

如果不想安装 Python，可以用 PyInstaller 打包：

```powershell
pip install pyinstaller
pyinstaller --noconfirm --onefile --name mcpackup --add-data "mcpackup;mcpackup" -m mcpackup.cli
```

或者运行仓库里的 `scripts/build_exe.ps1`。打包后的 `dist\mcpackup.exe` 可以直接双击运行（默认无参数会打印帮助，建议创建快捷方式指向 `dist\mcpackup.exe web`）。

---

## 目录结构

```
mcpackup/
├── cli.py            # 命令行
├── web.py            # 本地 Web 服务
├── web_assets.py     # 内嵌网页
├── axolotl.py        # 美西螈启动器实例发现与 DB 读取
├── pack.py           # mrpack / CurseForge zip 解析
├── planner.py        # 升级计划生成
├── merger.py         # 三方合并
├── executor.py       # 备份 / 应用 / 回滚
├── resolver.py       # 更新源解析
├── state.py          # 本地状态
├── models.py         # 数据模型
├── util.py           # 通用工具
└── sources/          # Modrinth / CurseForge / GitHub / 本地文件
```

## 许可证

MIT
