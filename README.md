# Defly · 工业检测报告审查系统

第一版基线取自原 18063 运行版源码。工作台和公司接口共用审查核心及任务库，通过机构账号或 SaaS 应用的租户授权分别受理。公司接口默认入库，开启租户审查授权及生效模型后才由 Worker 派发。「已入库」表示尚未执行审查。

## 开发验收

工作台展示见[前端展示规范](docs/前端展示规范.md)。[历史稿](docs/archive/)仅用于追溯旧版讨论和提示词。[C2 原文](docs/C2-六份提示词.md)仍由回归测试读取。

可用保存的 `*-view.json` 离线核对审查概览。进入 `frontend`，使用已安装的依赖和 Playwright Chromium 执行以下命令。使用本机 Chrome 时可设置环境变量 `CHROME_PATH` 指向可执行文件。

```powershell
npm run build -- --outDir test-results/replay
node tests/replay.cjs ../../../dev-test/8002-live-acceptance/reading-deployed-12 test-results/replay
```

脚本在浏览器中拦截请求并使用本地文件回放，逐项检查正式意见和规范异常的顺序、编号、标题、说明与依据。此项不验证真实审查或下载接口。

## 本机环境

在仓库的开发工作树内执行以下命令。需要 PowerShell、Git 和正在运行的 Docker Desktop。

```powershell
./environment.ps1 -Action Config
./environment.ps1 -Action Up
./environment.ps1 -Action Status
./environment.ps1 -Action Logs
```

打开 [本机开发工作台](http://127.0.0.1:8002/) 或 [局域网开发工作台](http://192.168.101.239:8002/)。首次启动会创建独立空库、运行目录及本机账号密钥，`owner` 初始密码位于工作区的 `data/development/secrets/owner.secret`。日志命令将当前容器日志导出到 `data/development/logs/compose.log`。完整的环境划分和发布顺序参见[环境与发布](docs/环境与发布.md)。

正式工作树使用 `.env` 和 `docker-compose.yml`，开发工作树使用 `.env.dev` 和 `docker-compose.dev.yml`。首次配置时可分别从 `.env.example` 和 `.env.dev.example` 复制。按需在对应环境文件中配置 `STD_HOST`、`STD_PORT`、`BGE_URL`、`MINER_URL` 和 `MIL_URL`。规范原文和校核资料从各自 `data/<environment>/standards/` 读取，只读规范数据库凭据存放在该环境的 `secrets/std-ro.secret`。真实提交使用工作台配置的模型，按授权执行。

## 源码入口

| 路径 | 内容 |
| --- | --- |
| `runtime.py` | 工作台与公司入库接口的 API 入口 |
| `worker.py` | 审查队列的单实例 Worker 入口 |
| `backend/` | 审查核心、接口、交付和迁移 |
| `frontend/` | 工作台源码及 npm 锁文件 |
| `docker-compose.yml`、`docker-compose.dev.yml` | 正式和开发入口，引用同一份 `compose.yaml` 服务定义 |

公司接口字段见[公司系统集成接口文档](公司系统集成接口文档.md)。已启用的功能以实际运行入口为准。

正式环境从已提交的 `main` 发布，入口为 [本机正式工作台](http://127.0.0.1:8001/) 和 [局域网正式工作台](http://192.168.101.239:8001/)。平台管理员在「平台账户管理」开机构及首位机构管理员，人员随后用机构邀请加入。真实审查前需要配置并核验模型，公司接口还需要配置正式公司凭据并绑定一个内部机构。机构角色与模型继承见[权限方案](docs/机构账号与公司集成权限方案.md)，数据库约束及用量归属见 [PostgreSQL 表结构](docs/PostgreSQL账号与租户表结构.md)。

正式接管前按[公司接口接管顺序](docs/公司接口接管.md)核对。
