# 自动签到脚本

直接调用皎月连网页自身的登录与签到接口，自动完成登录 → 可签到预检 → 签到续期。

相比原先的 Playwright + 网易滑块 OCR 方案，新方案：

- 不触发前端滑块，不需要浏览器、Xvfb、ffmpeg 或 OCR 依赖
- 纯 Python 标准库实现，GitHub Actions 运行时间约十几秒
- 退出码准确：签到成功或处于「无需签到」的正常状态返回 `0`；登录失败、接口异常、非预期预检失败返回非 `0`

## 环境要求与本地运行

- Python 3.10+（无第三方依赖）
- 配置环境变量（也可写入同目录 `.env`）：

```bash
export SIGN_IN_USERNAME="你的手机号或邮箱"
export SIGN_IN_PASSWORD="你的密码"
python -u sign_in.py
```

Windows PowerShell：

```powershell
$env:SIGN_IN_USERNAME="你的手机号或邮箱"
$env:SIGN_IN_PASSWORD="你的密码"
python -u sign_in.py
```

## GitHub Action 部署

### 1. 添加 Secrets

在 GitHub 仓库 **Settings → Secrets and variables → Actions** 中确认已配置：

- `SIGN_IN_USERNAME`：账号（手机号或邮箱）
- `SIGN_IN_PASSWORD`：密码

### 2. 自动与手动运行

工作流默认每天北京时间 `00:00`（UTC `16:00`）运行。GitHub 定时任务在高峰期可能延迟，且网站签到窗口受「下次可签到时间」（通常为服务到期前约 2 小时）限制，请根据签到页显示的时间调整 cron 或手动触发：

**Actions → Daily Sign In → Run workflow**

## 目录说明

- `sign_in.py`：当前 Action 使用的主签到脚本（HTTP 接口方式）
- `slider_solver.py`、`config/`：早期 Playwright 滑块方案的遗留代码，当前工作流不再调用

> 本脚本与皎月连官方无关，仅供个人账号日常自动续期使用，请遵守网站使用条款。
