<p align="center">
  <img src="icon.png" alt="Haohan EVSE" width="128" />
</p>

# Haohan EVSE · 浩瀚能源家充桩 Home Assistant 集成

把绑定在**银河 App**（浩瀚能源平台）下的家充桩接入 Home Assistant，读取设备状态、年度/月度充电统计和每次充电明细。**无需第三方依赖，全部使用 Python 标准库。**

> 非官方项目，基于对官方 App 非公开接口的逆向实现。仅供自有设备的个人非商业使用，接口或签名策略可能随厂商更新而失效。

## 提供的实体

| 实体 | 说明 |
|---|---|
| `家充桩 状态` | 设备状态描述，属性含状态码、蓝牙名、固件版本等 |
| `家充桩 年度充电量` | kWh，属性含历年统计 |
| `家充桩 年度充电次数` | 次 |
| `家充桩 本月充电量` | kWh，属性含按月统计 |
| `家充桩 本月充电次数` | 次 |
| `家充桩 最近一次充电量` | kWh，属性含起止时间、充电方式、最近 20 条订单 |
| `家充桩 登录令牌剩余天数` | 天，用于监控是否需要重新抓包 |
| `家充桩 充电记录` | 次，值为年度订单数；属性含最近 50 条充电明细、年度/月度汇总及导出地址 |

### 本地优先存储与自适应降频（v0.2.0）

集成在 HA 配置目录维护一个独立的 SQLite 数据库 `/config/haohan_evse_charges.db`，保存所有已同步的充电订单（按 `startTime|endTime|power` 去重合并），不会被 recorder 的 `purge_keep_days` 清理；同时兼容导入旧版 `haohan_charges.json`。

| 调用 | 频率 | 接口数 |
|---|---|---|
| 设备状态 `getMyEquipmentDetail` | 空闲每 60 分钟、充电中每 10 分钟自适应 | 1 次/次 |
| 订单与统计全量同步 | 每 6 小时，且每次「充电中 → 空闲」后立即同步 | 约 8 次/次 |
| 其他轮询 | 仅读本地 SQLite，不请求云端 | 0 次 |

相比每 5 分钟全量拉取（约 2300 次请求/天），空闲状态下降到约 **56 次/天**。云端接口失败时自动回退本地库，实体仍可用；`家充桩 状态` 实体的属性中可查看 `sync_last_cloud_sync`、`sync_poll_interval_min`、`sync_local_order_count`、`sync_sync_error`。三个间隔均可在「配置 → 选项」中调整。

> 为什么不用 HA recorder 的 PostgreSQL 表直接存订单明细：recorder 表结构由 HA 内部管理且会按保留期清理，自定义集成直接写入非官方支持。订单明细存独立 SQLite，状态/统计曲线仍由 HA recorder 自动记录，两者互补。

### 历史记录与充电明细

- **HA 历史曲线**：电量/次数类传感器带 `state_class: total`，可在实体详情页查看历史曲线与「统计」图表（能源仪表盘）。HA 只在状态值变化时才写入一条记录，长期不充电时曲线不会有新点，属正常现象。
- **充电订单明细**：每次同步会把本地合并后的完整订单写入 `/config/www/haohan_charges.json`，可通过 `http://<HA地址>/local/haohan_charges.json` 访问，配合 `apexcharts-card` / `flex-table-card` 等卡片展示每次充电的时间、电量与方式；也可直接展开 `家充桩 充电记录` 实体的属性查看最近 50 条。
- 云端只保留当年及近 12 个月的统计，历史曲线受 HA recorder 保留期限限制（默认 10 天，可在 `configuration.yaml` 的 `recorder: purge_keep_days` 调整）。

## 安装

### 方式一：HACS（推荐）

1. HACS → 右上角「⋮」→ **自定义仓库**
2. 仓库填 `https://github.com/austin-xbw/haohan-evse-ha`，类别选 **集成（Integration）**
3. 添加后在 HACS 中搜索 **Haohan EVSE** 并安装
4. 重启 Home Assistant
5. 设置 → 设备与服务 → 添加集成 → 搜索 **Haohan EVSE**

### 方式二：手动安装

把 `custom_components/haohan_evse` 整个目录复制到 HA 配置目录下的 `custom_components/`，重启 HA，再按上面第 5 步添加集成。

## 第一次配置：抓包获取参数

本集成**不实现短信/一键登录**，首次使用需要你自己从银河 App 抓一次包，把授权参数填进配置表单。签名由集成本地计算，之后无需再抓包（除非会话被顶掉）。

### 抓包准备

- **iOS**：可用 Stream、Charles 或 mitmproxy，在手机上安装并信任自签 CA 证书，设置 Wi-Fi HTTP 代理指向电脑。
- **Android**：可用 HttpCanary / Charles，同样安装信任 CA。

### 需要提取的字段

代理抓包时打开银河 App 的 **家桩服务 / 充电记录** 页面。

**① 抓任意一条发往 `sea-home-prod.haohanpower.tech` 的 POST**（例如 `/app/equipment/v2/manage/getMyEquipmentDetail`）：

| 表单字段 | 来源 |
|---|---|
| `authorization` | 请求头 `authorization`（`Bearer ...` 或裸 JWT 均可） |
| `ctoken` | 请求头 `ctoken` |
| `equipment_id` | 请求体 `equipmentId` |
| `provider_no` | 请求体 `providerNo`（常见 `GEEGA_WDZ`） |
| `source_type_key` | 请求体 `sourceTypeKey`（常见 `0010000`） |

填这 5 项即可正常使用，但 JWT 约 **7 天**过期，到期后需重新抓包。

**② 建议同时抓 `galaxy-user-api.geely.com/api/v1/login/refresh?...`（启用自动续期）**：

| 表单字段 | 来源 |
|---|---|
| `refresh_token` | 响应 `data.centerTokenDto.refreshToken` |
| `device_id` | 该请求 URL 中的 `deviceId` 参数 |
| `user_id` | 请求头 `gl_user_id` |

填齐这 3 项后，集成会在令牌剩余不足 2 天或距上次刷新超过 1 天时自动执行：

`refreshToken → centerToken → OAuth code → authToken → JWT + ctoken`

每次刷新会滚动延长 `refreshToken` 7 天，并把新凭据写回 HA 配置条目，可长期无人值守运行。

### 自动续期的注意事项

- **不要在手机银河 App 里手动退出登录或重新登录**，这会生成新会话并顶掉旧 `refreshToken`，导致 HA 续期失败（表现为令牌剩余天数归零、数据不再更新）。
- 一旦被顶掉，按上面步骤重新抓一次包，在集成的「配置 → 选项」里更新凭据即可，无需删除重建。
- 若续期失败，集成会保留上一次可用状态并在下一个轮询周期重试，不会导致实体消失。

## 隐私说明

所有凭据仅保存在本地 Home Assistant 的配置条目中（`.storage/core.config_entries`），集成只与浩瀚能源 / 吉利官方接口通信，不向任何第三方服务器上报数据，也不包含遥测或统计代码。

## 免责声明

本项目与吉利、银河、浩瀚能源无任何官方关联。逆向非公开接口可能违反相应服务条款，且厂商随时可能调整接口或风控策略导致本集成失效。使用者应自行评估风险，仅用于自己合法拥有的设备。作者不承担由此产生的任何责任。
