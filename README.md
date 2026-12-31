<p align="center">
  <img src="icon.png" alt="Haohan EVSE" width="128" />
</p>

# Haohan EVSE · 浩瀚能源家充桩 HA 集成

将银河 App（浩瀚能源平台）下的家充桩接入 Home Assistant，提供设备状态、年度/月度充电统计与充电明细。**零第三方依赖，仅用 Python 标准库。**

> 非官方项目，基于非公开接口逆向，仅供自有设备个人使用；厂商更新接口或风控可能导致失效。

## 实体

| 实体 | 说明 |
|---|---|
| 家充桩 状态 | 设备状态，属性含状态码、蓝牙名、固件版本、同步状态 |
| 家充桩 年度充电量 / 年度充电次数 | kWh / 次，属性含历年统计 |
| 家充桩 本月充电量 / 本月充电次数 | kWh / 次，属性含按月统计 |
| 家充桩 最近一次充电量 | kWh，属性含起止时间、充电方式、最近 20 条订单 |
| 家充桩 登录令牌剩余天数 | 天，用于监控是否需要重新抓包 |
| 家充桩 充电记录 | 年度订单数，属性含最近 50 条明细与汇总 |
| 家充桩 启动充电 / 停止充电 | 按钮，下发云端启停指令，属性含上次命令结果 |

电量/次数类传感器带 `state_class: total`，可在实体详情页查看 HA 历史曲线与能源统计；完整订单另导出到 `/config/www/haohan_charges.json`（`http://<HA地址>/local/haohan_charges.json`），可配合 `apexcharts-card` / `flex-table-card` 展示。

### 充电控制（v0.3.0）

「启动充电」「停止充电」按钮通过银河 App 的云端接口下发真实指令，成功后立即刷新设备状态（充电结束时自动触发一次订单同步）。**按钮会实际控制强电设备**，建议在前端卡片上配置二次确认，或不要把按钮暴露给误触入口；若指令失败会在 HA 日志与按钮属性 `last_command_code` / `last_command_message` 中显示原因。

## 安装

**HACS（推荐）**：HACS →「⋮」→ 自定义仓库 → 填 `https://github.com/austin-xbw/haohan-evse-ha`（类别：集成）→ 安装 **Haohan EVSE** → 重启 HA。

**手动**：把 `custom_components/haohan_evse` 复制到 HA 配置目录的 `custom_components/`，重启 HA。

之后：设置 → 设备与服务 → 添加集成 → 搜索 **Haohan EVSE**。

## 首次配置：抓包填参数

本集成不做短信/一键登录，首次需在手机安装信任自签 CA 并用代理抓包（iOS：Stream / Charles / mitmproxy；Android：HttpCanary / Charles），打开银河 App 的**家桩服务 / 充电记录**页面。

**① 抓任意一条发往 `sea-home-prod.haohanpower.tech` 的 POST**（如 `/app/equipment/v2/manage/getMyEquipmentDetail`）：

| 配置项 | 来源 |
|---|---|
| `authorization` | 请求头 `authorization`（`Bearer ...` 或裸 JWT） |
| `ctoken` | 请求头 `ctoken` |
| `equipment_id` | 请求体 `equipmentId` |
| `provider_no` | 请求体 `providerNo`（常见 `GEEGA_WDZ`） |
| `source_type_key` | 请求体 `sourceTypeKey`（常见 `0010000`） |

填这 5 项即可用，但 JWT 约 7 天过期。**建议同时抓 `galaxy-user-api.geely.com/api/v1/login/refresh?...` 以启用自动续期**：

| 配置项 | 来源 |
|---|---|
| `refresh_token` | 响应 `data.centerTokenDto.refreshToken` |
| `device_id` | 该请求 URL 的 `deviceId` 参数 |
| `user_id` | 请求头 `gl_user_id` |

填齐后会在令牌不足 2 天或距上次刷新超过 1 天时自动滚动续期并写回配置条目，可长期无人值守。

## 本地存储与轮询

订单存于独立 SQLite `/config/haohan_evse_charges.db`（按 `startTime|endTime|power` 去重，不受 recorder `purge_keep_days` 清理），兼容导入旧版 `haohan_charges.json`。设备状态空闲每 60 分钟、充电中每 10 分钟轮询；订单全量同步每 6 小时及充电结束时执行；其余只读本地库，空闲约 56 次请求/天。云端故障时回退本地库，实体仍可用。三个间隔可在「配置 → 选项」调整，状态属性中可查看 `sync_last_cloud_sync`、`sync_poll_interval_min`、`sync_local_order_count`、`sync_sync_error`。

> 订单明细不直接写 HA recorder 的 PostgreSQL 表（内部管理且会清理）；状态/统计曲线仍由 recorder 自动记录。

## 注意事项

- **不要在手机银河 App 里退出或重新登录**，否则会顶掉旧 `refreshToken` 导致续期失败；被顶掉后重新抓包，在「配置 → 选项」更新凭据即可，无需删除重建。
- 凭据仅保存在本地 HA 配置条目（`.storage/core.config_entries`），只与浩瀚能源 / 吉利官方接口通信，无第三方上报或遥测。
- 与吉利、银河、浩瀚能源无官方关联，请自行评估风险，仅用于自己合法拥有的设备。
