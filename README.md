# smart-ledger · 智能记账站

> Python 标准库零依赖的个人记账系统：票据 AI 识别、月报结算、预算趋势、回收站与整库备份。
> A zero-dependency (Python stdlib only) personal ledger: AI receipt capture, monthly reports, budgets, trends, trash & full backup.

[![Live Demo](https://img.shields.io/badge/Live%20Demo-ledger.zzurvanaes.info-00c8ff)](https://ledger.zzurvanaes.info)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
![Python](https://img.shields.io/badge/Python-%E6%A0%87%E5%87%86%E5%BA%93%E9%9B%B6%E4%BE%9D%E8%B5%96-3776ab)
![SQLite](https://img.shields.io/badge/DB-SQLite-003b57)

## 🌐 在线演示

**https://ledger.zzurvanaes.info** （公开注册 / 登录，数据按帐号隔离）

## ✨ 功能特性

- **记帐 CRUD**：收支类型 / 商家 / 标签 / 报销状态 / 票据关联，详情展开
- **票据 AI 识别**：多文件上传 → 本机 Ollama qwen2.5vl:7b 视觉识别 → 草稿人工核对入帐（自动挂票据）
- **月统计 + 预算**：首页环形图、分类月预算（超支红标 + 提醒横幅）、80% / 100% 上限提醒
- **帐单流水** `/ledger`：按日分组 + 组合筛选 + CSV 导出、批量删除 / 修改（单次 ≤200 条）
- **深化月报** `/reports`：收支结余三栏、每日明细、分类×方式交叉表、商家 TOP、标签统计、月报 CSV、每月自动结算
- **周期记帐** `/recurring`：每月 1–28 日自动入帐，可暂停 / 恢复，防重复生成
- **趋势洞察** `/trends`：近 6/12/24 月零依赖 SVG 趋势、储蓄率、分类对比
- **回收站** `/trash`：软删除保留 30 天可恢复，到期自动清理
- **整库备份**：一键 JSON 备份下载 + 恢复预览→确认（只增不覆盖）
- **CSV 导入**：预览→确认，兼容本站导出与简化模板（≤2000 行 / 2MB）
- **多色彩体系**：10 预设分类专属色 + 20 色调色盘自动分配 + 个人自订配色；五套主题（含夜间）随帐号持久化
- **语音播报**：可选接本机 MOSS 音色服务朗读账单（离线不影响核心功能）

## 🛠 技术栈

- **后端**：纯 Python 标准库（`http.server.ThreadingHTTPServer` + `sqlite3`），**无任何第三方依赖**
- **前端**：原生 JS + CSS（`static/`，零依赖 SVG 图表）
- **AI**：本机 Ollama HTTP API（可选）
- **部署**：仅绑 127.0.0.1 + Cloudflare 命名隧道

## 🚀 本地运行

```bash
python server.py
# 打开 http://127.0.0.1:8799
```

环境变量：`LEDGER_PORT`（默认 8799）、`LEDGER_PUBLIC_ORIGIN`、`LEDGER_DATA_DIR`（默认 `./data`，首次运行自动建库）。

票据识别需本机 Ollama 运行 `qwen2.5vl:7b`；未运行时识别入口优雅降级，其余功能不受影响。

## 🧪 测试

`tests/` 共 **675 项**断言全绿（帐号 / CRUD / 预算 / 月报 / 周期 / 趋势 / 回收站 / 备份恢复 / CSV 导入导出 / 配色主题）。

> 测试使用一次性帐号与临时数据目录；跑完建议重启服务清除 IP 限速锁定并执行 cleanup。

## 🔒 安全说明

- 密码加盐哈希、会话密钥运行时随机生成（`data/session-secret.key`，**不入库**）
- 仓库不含 `data/`（数据库 / 票据上传 / 密钥）与 `logs/`
- 在线演示站的真实帐单数据不随仓库分发

## 📄 License

[MIT](LICENSE) © 2026 叶宥宏 (yeyh0424)