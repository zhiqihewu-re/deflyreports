# 开发统一入口

在 dev 根目录运行 ./environment.ps1 -Environment development -Action Up。
工作台、主审接口与公司接口共用 8002。局域网访问使用 .env.dev 中的 DEFLY_STACK_LAN_IP。

- 工作台 http://127.0.0.1:8002/
- 服务健康 http://127.0.0.1:8002/healthz
- 集成健康 http://127.0.0.1:8002/api/integration/health
- 公司接口使用 X-API-Key，TenantId 随任务传递。沙箱联调使用 POST /api/integration/sandbox/submit。
- INTEGRATION_ENDPOINTS 定义文件和回调域名。正式域名在正式发布时对接，开发环境无需穿透。
