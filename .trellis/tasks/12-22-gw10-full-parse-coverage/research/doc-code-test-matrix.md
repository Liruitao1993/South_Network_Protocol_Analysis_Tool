# 协议10 规范-代码-测试三方对照矩阵

> 权威依据：
> - 数据链路层：`国网新一代协议/双模通信互联互通技术规范 第4-2部分：数据链路层通信协议-会议讨论修订-20260723-V6(2).pdf`
> - 应用层：`国网新一代协议/双模通信互联互通技术规范 第4-3部分：新一代应用层协议.md`
> - 检测扩展命令：`国网新一代协议/1.2　检测扩展命令.md`
>
> 状态口径：`已实现`（线格式字段/枚举已结构化解析）、`保留-未定义`（规范未定义字段，按原始 HEX 保留）、`不适用解析`（纯流程/时序/示例/服务原语，无线上字段）。
> 测试锚点：`test_gw10_full_coverage.py::test_*`、`test_gw_new_gen.py::test_*`、`test_gw_ext_cmd.py` 的 Test 编号。

## 4-2 V6 数据链路层（表1~表150）

| 表号 | 字段/枚举 | 代码位置 | 状态 | 测试函数/断言 |
| --- | --- | --- | --- | --- |
| 表1 | MAC 帧头固定域字段（标准/单跳共用语义） | `gw_new_gen_parser.py:_parse_mac_std_header` / `_parse_mac_singlehop_header` | 已实现 | `test_parse_levels_and_entries` |
| 表2 | 标准 MAC 帧头格式（16B + MAC地址标志12B） | `gw_new_gen_parser.py:_parse_mac_std_header` / `_detect_std_fixed_len` / `_get_mac_header_length` | 已实现 | `test_std_mac_header_versioning`、`test_parse_levels_and_entries` |
| 表3 | 单跳 MAC 帧头格式（4B，消息类型 0/1/128/129） | `gw_new_gen_parser.py:_parse_mac_singlehop_header` / `SINGLEHOP_MSG_TYPES` / `gw_new_gen_mme_parser.py:parse_singlehop_msdu` | 已实现 | `test_singlehop_header_versioning`、`test_mme_all_types` |
| 表4 | MPDU 帧控制字段（DT/网络类型/NID/保留/VF/版本/FCCS） | `gw_new_gen_parser.py:_parse_fc` / `_fccs_valid` | 已实现 | `test_fc_vf_v6_layout`、`test_parse_levels_and_entries` |
| 表5 | 信标帧的可变区域 | `gw_new_gen_parser.py:_parse_fc_vf(dt=0)` | 已实现 | `test_fc_vf_v6_other_frames` |
| 表6 | FC 符号数（按 FC 通信频段查表） | `gw_new_gen_parser.py:_parse_fc_vf`（FC符号数编码名） | 已实现 | `test_fc_vf_v6_layout`（帧内仅携带标准/长/短FC编码；频段→符号数依赖网络FC频段，帧内不携带，按编码名称输出） |
| 表7 | 数据帧的可变区域（含子载波配置表ID/载荷增益约定） | `gw_new_gen_parser.py:_parse_fc_vf(dt=1,ftype=0)` | 已实现 | `test_fc_vf_v6_layout`、`test_sof_fc_not_misread_as_mme` |
| 表8 | 物理块类型（PB72/136/264/520） | `gw_new_gen_parser.py:_PB_SIZES` / `_parse_fc_vf` | 已实现 | `test_fc_vf_v6_layout` |
| 表9 | 信道评估帧可变区域 | `gw_new_gen_parser.py:_parse_fc_vf(dt=1,ftype=1)` | 已实现 | `test_fc_vf_v6_other_frames` |
| 表10 | OFDMA 下行帧的 FC 可变区域 | `gw_new_gen_parser.py:_parse_fc_vf(dt=1,ftype=2)` | 已实现 | `test_fc_vf_v6_other_frames`、`test_efc_tables_11_13` |
| 表11 | OFDMA 下行帧的扩展帧控制（16B + CRC-24） | `gw_new_gen_parser.py:_parse_efc(ftype=2)` / `parse_to_table` eFC 分支 | 已实现 | `test_efc_tables_11_13`、`test_efc_offsets_and_truncation`、`test_fc_efc_hrf` |
| 表12 | TDA 下行帧的 FC 可变区域 | `gw_new_gen_parser.py:_parse_fc_vf(dt=1,ftype=3)` | 已实现 | `test_fc_vf_v6_other_frames` |
| 表13 | TDA 下行帧的扩展帧控制（16B + CRC-24） | `gw_new_gen_parser.py:_parse_efc(ftype=3)` | 已实现 | `test_efc_tables_11_13`、`test_fc_efc_hrf` |
| 表14 | 选择确认帧不反馈 SNR 的可变区域 | `gw_new_gen_parser.py:_parse_fc_vf(dt=2, snr_fb=0)` | 已实现 | `test_fc_vf_v6_other_frames` |
| 表15 | 选择确认帧反馈 SNR 的可变区域 | `gw_new_gen_parser.py:_parse_fc_vf(dt=2, snr_fb=1)` | 已实现 | `test_fc_vf_v6_other_frames` |
| 表16 | 网间协调的可变区域 | `gw_new_gen_parser.py:_parse_fc_vf(dt=3)` | 已实现 | `test_fc_vf_v6_other_frames` |
| 表17 | 无线信标帧的可变区域 | `gw_new_gen_parser.py:_parse_hrf_fc_vf(dt=0)` | 已实现 | `test_hrf_vf_tables_17_18_19`、`test_fc_efc_hrf` |
| 表18 | 无线 SOF 帧的可变区域 | `gw_new_gen_parser.py:_parse_hrf_fc_vf(dt=1)` | 已实现 | `test_hrf_vf_tables_17_18_19`、`test_fc_efc_hrf` |
| 表19 | 无线选择确认帧的可变区域 | `gw_new_gen_parser.py:_parse_hrf_fc_vf(dt=2)` | 已实现 | `test_hrf_vf_tables_17_18_19`、`test_fc_efc_hrf` |
| 表20 | 物理块头的格式（序列号/起始/结束） | `gw_new_gen_parser.py:_pbh_row` / `_parse_pb_by_frame_type` | 已实现 | `test_pb_only_sof`、`test_parse_levels_and_entries` |
| 表21 | 标准信标数据载荷字段 | `gw_new_gen_beacon_parser.py:parse_beacon_payload`（compact=0） | 已实现 | `test_beacon_tables` |
| 表22 | 信标管理信息格式（条目数+条目） | `gw_new_gen_beacon_parser.py:parse_beacon_management_info` | 已实现 | `test_beacon_tables` |
| 表23 | 信标条目头（1B/2B 长度与类型） | `gw_new_gen_beacon_parser.py:parse_beacon_management_info` / `_BEACON_ENTRY_NAMES` | 已实现 | `test_beacon_tables` |
| 表24 | 站点能力条目（17B） | `gw_new_gen_beacon_parser.py:_parse_site_capability` | 已实现 | `test_beacon_tables` |
| 表25 | 路由参数通知条目（8B） | `gw_new_gen_beacon_parser.py:_parse_route_param` | 已实现 | `test_beacon_tables` |
| 表26 | 频段变更条目（5B） | `gw_new_gen_beacon_parser.py:_parse_band_change` | 已实现 | `test_beacon_tables` |
| 表27 | 时隙分配条目（固定17B+变长） | `gw_new_gen_beacon_parser.py:_parse_slot_allocation` | 已实现 | `test_beacon_tables` |
| 表28 | 非中央信标信息字段 | `gw_new_gen_beacon_parser.py:_parse_slot_allocation` | 已实现 | `test_beacon_tables` |
| 表29 | CSMA 时隙信息字段 | `gw_new_gen_beacon_parser.py:_parse_slot_allocation` | 已实现 | `test_beacon_tables` |
| 表30 | 绑定 CSMA 时隙信息字段 | `gw_new_gen_beacon_parser.py:_parse_slot_allocation` | 已实现 | `test_beacon_tables` |
| 表31 | 无线信道变更条目（6B） | `gw_new_gen_beacon_parser.py:_parse_wireless_channel_change` | 已实现 | `test_beacon_tables` |
| 表32 | 万年历条目（8B） | `gw_new_gen_beacon_parser.py:_parse_calendar` | 已实现 | `test_beacon_tables` |
| 表33 | 信标机制切换条目（5B） | `gw_new_gen_beacon_parser.py:_parse_beacon_mech_switch` | 已实现 | `test_beacon_tables` |
| 表34 | 代理角色条目（12bit 紧凑 TEI） | `gw_new_gen_beacon_parser.py:_parse_proxy_role` | 已实现 | `test_beacon_tables` |
| 表35 | 发现列表条目（TLV，1/2B 长度） | `gw_new_gen_beacon_parser.py:_parse_discovery_list` | 已实现 | `test_beacon_tables` |
| 表36 | 精简信标数据载荷字段 | `gw_new_gen_beacon_parser.py:parse_beacon_payload`（compact=1） | 已实现 | `test_beacon_tables` |
| 表37 | 精简信标站点能力及时隙条目（17B） | `gw_new_gen_beacon_parser.py:_parse_compact_entry` | 已实现 | `test_beacon_tables` |
| 表38 | 管理消息报文头格式（MMTYPE 2B + 保留 2B） | `gw_new_gen_mme_parser.py:parse_management_message` | 已实现 | `test_mme_all_types`、`test_direct_mgmt_after_fc` |
| 表39 | 管理消息类型（除 0x0008 外 19 项） | `gw_new_gen_mme_parser.py:MMETYPE_NAMES` / `_MME_CONTENT_PARSERS` | 已实现 | `test_mme_all_types`、`test_mme_v6_types` |
| 表39 | 0x0008 管理消息类型（规范标注保留） | `gw_new_gen_mme_parser.py:_parse_discover_list_mme` | 保留-未定义 | `test_mme_all_types`（命中时附推断提示；内容不符表56时原始显示） |
| 表40 | 关联请求报文格式（88B） | `gw_new_gen_mme_parser.py:_parse_assoc_req` | 已实现 | `test_mme_all_types` |
| 表41 | 站点版本信息字（10B） | `gw_new_gen_mme_parser.py:_parse_assoc_req` | 已实现 | `test_mme_all_types` |
| 表42 | 版本时间字段（年/月/日） | `gw_new_gen_mme_parser.py:_parse_assoc_req` | 已实现 | `test_mme_all_types` |
| 表43 | 关联确认报文格式 | `gw_new_gen_mme_parser.py:_parse_assoc_cnf` | 已实现 | `test_mme_all_types` |
| 表44 | 关联请求的确认结果枚举 | `gw_new_gen_mme_parser.py:ASSOC_RESULTS` | 已实现 | `test_mme_all_types` |
| 表45 | 路由表信息字段 | `gw_new_gen_mme_parser.py:_parse_assoc_cnf` | 已实现 | `test_mme_all_types` |
| 表46 | 路由子站点表（直连发现/代理/子站点） | `gw_new_gen_mme_parser.py:_parse_assoc_cnf` | 已实现 | `test_mme_all_types` |
| 表47 | 关联汇总指示报文格式 | `gw_new_gen_mme_parser.py:_parse_assoc_gather` | 已实现 | `test_mme_all_types` |
| 表48 | 站点信息字段（MAC+TEI+保留） | `gw_new_gen_mme_parser.py:_parse_assoc_gather` | 已实现 | `test_mme_all_types` |
| 表49 | 代理变更请求报文格式（24B） | `gw_new_gen_mme_parser.py:_parse_change_proxy_req` | 已实现 | `test_mme_all_types` |
| 表50 | 代理变更请求确认报文格式 | `gw_new_gen_mme_parser.py:_parse_change_proxy_cnf` | 已实现 | `test_mme_all_types` |
| 表51 | 子站点条目（2B） | `gw_new_gen_mme_parser.py:_parse_change_proxy_cnf` | 已实现 | `test_mme_all_types` |
| 表52 | 代理变更请求确认报文（位图版） | `gw_new_gen_mme_parser.py:_parse_change_proxy_bitmap_cnf` | 已实现 | `test_mme_all_types` |
| 表53 | 离线指示报文格式 | `gw_new_gen_mme_parser.py:_parse_leave_ind` | 已实现 | `test_mme_all_types` |
| 表54 | 站点 MAC 地址字段（离线站点列表） | `gw_new_gen_mme_parser.py:_parse_leave_ind` | 已实现 | `test_mme_all_types` |
| 表55 | 心跳检测报文格式 + 发现站点位图 | `gw_new_gen_mme_parser.py:_parse_heartbeat` | 已实现 | `test_mme_all_types` |
| 表56 | 发现列表报文格式（载波） | `gw_new_gen_mme_parser.py:_parse_discover_list_mme` / `_parse_discover_list` / `_parse_info_units` | 已实现 | `test_mme_all_types` |
| 表57 | 站点属性信息格式（23B） | `gw_new_gen_mme_parser.py:_parse_station_attr` | 已实现 | `test_mme_all_types` |
| 表58 | 代理 BRU SNR 信息（8×4bit） | `gw_new_gen_mme_parser.py:_decode_bru_snr32` / `_parse_station_attr` | 已实现 | `test_mme_all_types` |
| 表59 | 站点路由信息格式（2B/条） | `gw_new_gen_mme_parser.py:_parse_route_info` | 已实现 | `test_mme_all_types` |
| 表60 | 路由类型字段枚举 | `gw_new_gen_mme_parser.py:ROUTE_TYPES` | 已实现 | `test_mme_all_types` |
| 表61 | 邻居节点信道信息非位图格式 | `gw_new_gen_mme_parser.py:_parse_channel_info_nonbitmap` | 已实现 | `test_mme_all_types` |
| 表62 | 信道信息组合类型取值与字段长度（载波） | `gw_new_gen_mme_parser.py:_CARRIER_CH_INFO` | 已实现 | `test_mme_all_types` |
| 表63 | 接收率长度定义（8bit/6bit） | `gw_new_gen_mme_parser.py:_decode_recv_rate` | 已实现 | `test_mme_all_types` |
| 表64 | 平均信噪比长度定义（4bit/6bit） | `gw_new_gen_mme_parser.py:_decode_avg_snr` | 已实现 | `test_mme_all_types` |
| 表65 | 4 比特平均信噪比映射值（载波） | `gw_new_gen_mme_parser.py:_AVG_SNR4_CARRIER` | 已实现 | `test_mme_all_types` |
| 表66 | 信号强度长度定义（4/6/8bit） | `gw_new_gen_mme_parser.py:_decode_signal_strength` | 已实现 | `test_mme_all_types` |
| 表67 | 4 比特信号强度长度映射（载波） | `gw_new_gen_mme_parser.py:_RSSI4_CARRIER` | 已实现 | `test_mme_all_types` |
| 表68 | 6 比特信号强度长度映射（载波） | `gw_new_gen_mme_parser.py:_decode_signal_strength` | 已实现 | `test_mme_all_types` |
| 表69 | 邻居节点信道信息位图格式 | `gw_new_gen_mme_parser.py:_parse_channel_info_bitmap` | 已实现 | `test_mme_all_types` |
| 表70 | 位图版信道信息组合类型（载波） | `gw_new_gen_mme_parser.py:_CARRIER_BMP_CH_INFO` | 已实现 | `test_mme_all_types` |
| 表71 | 通信成功率上报报文格式 | `gw_new_gen_mme_parser.py:_parse_success_rate` | 已实现 | `test_mme_all_types` |
| 表72 | 通信成功率信息（4B/条） | `gw_new_gen_mme_parser.py:_parse_success_rate` | 已实现 | `test_mme_all_types` |
| 表73 | 网络冲突上报报文格式（含网络号字节宽度） | `gw_new_gen_mme_parser.py:_parse_network_conflict` | 已实现 | `test_mme_all_types` |
| 表74 | 邻居网络条目 | `gw_new_gen_mme_parser.py:_parse_network_conflict` | 已实现 | `test_mme_all_types` |
| 表75 | 过零 NTB 采集指示报文格式 | `gw_new_gen_mme_parser.py:_parse_zc_collect` | 已实现 | `test_mme_all_types` |
| 表76 | 过零 NTB 采集站点枚举 | `gw_new_gen_mme_parser.py:_parse_zc_collect` | 已实现 | `test_mme_all_types` |
| 表77 | 过零 NTB 采集周期枚举 | `gw_new_gen_mme_parser.py:_parse_zc_collect` | 已实现 | `test_mme_all_types` |
| 表78 | 过零 NTB 告知报文格式 | `gw_new_gen_mme_parser.py:_parse_zc_report` | 已实现 | `test_mme_all_types` |
| 表79 | 过零 NTB 差值格式（12bit 紧凑比特流） | `gw_new_gen_mme_parser.py:_read_packed_12bit` / `_parse_zc_report` | 已实现 | `test_mme_all_types` |
| 表80 | 网络诊断报文格式 | `gw_new_gen_mme_parser.py:_parse_diagnose` | 已实现 | `test_mme_all_types` |
| 表81 | 芯片厂商 ID 定义 | `gw_new_gen_mme_parser.py:VENDOR_IDS` | 已实现 | `test_mme_all_types` |
| 表82 | 无线信道冲突上报报文格式 | `gw_new_gen_mme_parser.py:_parse_rf_channel_conflict` | 已实现 | `test_mme_all_types` |
| 表83 | 邻居网络条目（无线信道号+Option） | `gw_new_gen_mme_parser.py:_parse_rf_channel_conflict` | 已实现 | `test_mme_all_types` |
| 表84 | 无线发现列表报文格式 | `gw_new_gen_mme_parser.py:parse_singlehop_msdu(msg_type=0)` / `_parse_discover_list(rf=True)` | 已实现 | `test_mme_all_types` |
| 表85 | 无线站点属性信息格式（14B） | `gw_new_gen_mme_parser.py:_parse_rf_station_attr` | 已实现 | `test_mme_all_types` |
| 表86 | 无线站点路由信息格式 | `gw_new_gen_mme_parser.py:_parse_route_info` | 已实现 | `test_mme_all_types` |
| 表87 | 无线邻居节点信道信息非位图格式 | `gw_new_gen_mme_parser.py:_parse_channel_info_nonbitmap(rf=True)` | 已实现 | `test_mme_all_types` |
| 表88 | 无线信道信息组合类型取值与字段长度 | `gw_new_gen_mme_parser.py:_RF_CH_INFO` | 已实现 | `test_mme_all_types` |
| 表89 | 无线接收率长度定义 | `gw_new_gen_mme_parser.py:_decode_recv_rate` | 已实现 | `test_mme_all_types` |
| 表90 | 无线平均信噪比长度定义 | `gw_new_gen_mme_parser.py:_decode_avg_snr(rf=True)` | 已实现 | `test_mme_all_types` |
| 表91 | 4 比特平均信噪比映射值（无线） | `gw_new_gen_mme_parser.py:_AVG_SNR4_RF` | 已实现 | `test_mme_all_types` |
| 表92 | 无线信号强度长度定义 | `gw_new_gen_mme_parser.py:_decode_signal_strength(rf=True)` | 已实现 | `test_mme_all_types` |
| 表93 | 4 比特信号强度映射（无线） | `gw_new_gen_mme_parser.py:_RSSI4_RF` | 已实现 | `test_mme_all_types` |
| 表94 | 6 比特信号强度映射（无线） | `gw_new_gen_mme_parser.py:_decode_signal_strength(rf=True)` | 已实现 | `test_mme_all_types` |
| 表95 | 无线邻居节点信道信息位图格式 | `gw_new_gen_mme_parser.py:_parse_channel_info_bitmap(rf=True)` | 已实现 | `test_mme_all_types` |
| 表96 | 位图版信道信息组合类型（无线） | `gw_new_gen_mme_parser.py:_RF_BMP_CH_INFO` | 已实现 | `test_mme_all_types` |
| 表97 | 信道评估请求报文格式（4B） | `gw_new_gen_mme_parser.py:_parse_channel_assess_req` | 已实现 | `test_mme_all_types`、`test_mme_v6_types` |
| 表98 | 信道评估拒绝报文格式（4B） | `gw_new_gen_mme_parser.py:_parse_channel_assess_reject` | 已实现 | `test_mme_all_types` |
| 表99 | 信道评估参数更新报文格式 | `gw_new_gen_mme_parser.py:_parse_channel_assess_param_update` | 已实现 | `test_mme_all_types`、`test_mme_sat_tables_100_101` |
| 表100 | 子载波选择表格式（最多16段） | `gw_new_gen_mme_parser.py:_parse_sat_select_table` | 已实现 | `test_mme_sat_tables_100_101`、`test_mme_all_types` |
| 表101 | 比特加载表格式（最多32段） | `gw_new_gen_mme_parser.py:_parse_sat_bitload_table` | 已实现 | `test_mme_sat_tables_100_101`、`test_mme_all_types` |
| 表102 | 分组请求报文格式 | `gw_new_gen_mme_parser.py:_parse_group_req` | 已实现 | `test_mme_group_req_cnf_tables_102_105`、`test_mme_all_types` |
| 表103 | 邻居列表信息格式（3B/条） | `gw_new_gen_mme_parser.py:_parse_group_req` | 已实现 | `test_mme_group_req_cnf_tables_102_105`、`test_mme_all_types` |
| 表104 | 分组确认报文格式 | `gw_new_gen_mme_parser.py:_parse_group_cnf` | 已实现 | `test_mme_group_req_cnf_tables_102_105`、`test_mme_all_types` |
| 表105 | 组成员信息格式（2B/条） | `gw_new_gen_mme_parser.py:_parse_group_cnf` | 已实现 | `test_mme_group_req_cnf_tables_102_105`、`test_mme_all_types` |
| 表106 | VCS 定时器时长和状态迁移 | — | 不适用解析 | 纯 MAC 时序/状态机，无线上字段 |
| 表107 | CSMA/CA 退避参数 | — | 不适用解析 | 算法参数，非线上字段 |
| 表108 | 载波帧间隔取值范围 | — | 不适用解析 | 时序参数 |
| 表109 | 无线帧间隔取值范围 | — | 不适用解析 | 时序参数 |
| 表110 | 示例1 信标条目值 | — | 不适用解析 | 规范示例 |
| 表111 | 示例2 信标条目值 | — | 不适用解析 | 规范示例 |
| 表112 | 示例3 信标条目值 | — | 不适用解析 | 规范示例 |
| 表113 | 示例4 信标时隙条目值 | — | 不适用解析 | 规范示例 |
| 表114 | 示例5 信标时隙条目值 | — | 不适用解析 | 规范示例 |
| 表115 | 示例6 信标时隙条目值 | — | 不适用解析 | 规范示例 |
| 表116 | 示例7 信标时隙条目值 | — | 不适用解析 | 规范示例 |
| 表117 | CCO 路由表项 | — | 不适用解析 | 路由表示例，非线上字段 |
| 表118 | STA1 路由表项 | — | 不适用解析 | 路由表示例，非线上字段 |
| 表119 | STA2 路由表项 | — | 不适用解析 | 路由表示例，非线上字段 |
| 表120 | 邻居节点信息表项 | — | 不适用解析 | 邻居信息示例，非线上字段 |
| 表121 | 示例1 上行接收率交换老化表 | — | 不适用解析 | 老化表示例 |
| 表122 | 示例2 上行接收率老化表 | — | 不适用解析 | 老化表示例 |
| 表123 | 周期参数 | — | 不适用解析 | 运行时周期参数，非线上字段 |
| 表124 | 数据链路层数据传输服务原语 | — | 不适用解析 | 服务接口原语 |
| 表125 | MSDU 发送原语 | — | 不适用解析 | 服务接口原语 |
| 表126 | MSDU 接收原语 | — | 不适用解析 | 服务接口原语 |
| 表127 | 业务注册请求原语 | — | 不适用解析 | 服务接口原语 |
| 表128 | 业务注册确认原语 | — | 不适用解析 | 服务接口原语 |
| 表129 | 业务 LID 申请原语 | — | 不适用解析 | 服务接口原语 |
| 表130 | 业务 LID 确认原语 | — | 不适用解析 | 服务接口原语 |
| 表131 | 业务 LID 释放原语 | — | 不适用解析 | 服务接口原语 |
| 表132 | 数据链路层数据管理服务原语 | — | 不适用解析 | 服务接口原语 |
| 表133 | 网络拓扑查询原语 | — | 不适用解析 | 服务接口原语 |
| 表134 | 网络拓扑上报原语 | — | 不适用解析 | 服务接口原语 |
| 表135 | 网络拓扑上报单个表项信息原语 | — | 不适用解析 | 服务接口原语 |
| 表136 | 网络 NID 查询原语 | — | 不适用解析 | 服务接口原语 |
| 表137 | 网络 NID 上报原语 | — | 不适用解析 | 服务接口原语 |
| 表138 | 网络 NID 设置原语 | — | 不适用解析 | 服务接口原语 |
| 表139 | 邻居网络信息查询原语 | — | 不适用解析 | 服务接口原语 |
| 表140 | 邻居网络上报原语 | — | 不适用解析 | 服务接口原语 |
| 表141 | 邻居网络上报单个表项信息原语 | — | 不适用解析 | 服务接口原语 |
| 表142 | 白名单查询原语 | — | 不适用解析 | 服务接口原语 |
| 表143 | 白名单上报原语 | — | 不适用解析 | 服务接口原语 |
| 表144 | 白名单设置原语 | — | 不适用解析 | 服务接口原语 |
| 表145 | 无线信道组查询原语 | — | 不适用解析 | 服务接口原语 |
| 表146 | 无线信道组上报原语 | — | 不适用解析 | 服务接口原语 |
| 表147 | 无线信道组设置原语 | — | 不适用解析 | 服务接口原语 |
| 表148 | 无线信道查询原语 | — | 不适用解析 | 服务接口原语 |
| 表149 | 无线信道上报原语 | — | 不适用解析 | 服务接口原语 |
| 表150 | 无线信道设置原语 | — | 不适用解析 | 服务接口原语 |

## 4-3 应用层（表1~表56）

| 表号 | 字段/枚举 | 代码位置 | 状态 | 测试函数/断言 |
| --- | --- | --- | --- | --- |
| 表1 | 通用报文格式（端口号1B+报文ID 2B+控制字1B） | `gw_new_gen_parser.py:_parse_application_layer` / `detect_app_direction` | 已实现 | `test_app_28_ids`、`test_gw10_app_dispatch.py` |
| 表2 | 报文ID定义（28 个业务 ID 与端口） | `gw_new_gen_parser.py:MSG_IDS/PORT_NAMES` / `gw_new_gen_cmd_payloads.py:_COMMAND_PARSERS` | 已实现 | `test_matrix_and_registries`、`test_app_28_ids` |
| 表2 | 0x00A0 鉴权安全数据格式 | `gw_new_gen_cmd_payloads.py:_parse_auth_security` | 保留-未定义 | `test_app_28_ids`（4-3 未定义字段，原始 HEX） |
| 表2 | 0x00A4 配电信息上报数据格式 | `gw_new_gen_cmd_payloads.py:_parse_power_distribution_report` | 保留-未定义 | `test_app_28_ids`（4-3 未定义字段，原始 HEX） |
| 表3 | 抄表下行报文格式 | `gw_new_gen_cmd_payloads.py:_parse_meter_reading_downlink` / `_parse_header_meter_down` | 已实现 | `test_app_28_ids` |
| 表4 | 抄表上行报文格式 | `gw_new_gen_cmd_payloads.py:_parse_meter_reading_uplink` / `_parse_header_meter_up` | 已实现 | `test_app_28_ids` |
| 表5 | 启动从节点注册下行报文格式 | `gw_new_gen_cmd_payloads.py:_parse_start_node_registration` | 已实现 | `test_app_28_ids` |
| 表6 | 查询从节点注册下行报文格式 | `gw_new_gen_cmd_payloads.py:_parse_query_node_registration(dir=0)` | 已实现 | `test_app_28_ids` |
| 表7 | 查询从节点注册上行报文格式 | `gw_new_gen_cmd_payloads.py:_parse_query_node_registration(dir=1)` | 已实现 | `test_app_28_ids` |
| 表8 | 停止从节点注册下行报文格式 | `gw_new_gen_cmd_payloads.py:_parse_stop_node_registration` | 已实现 | `test_app_28_ids` |
| 表9 | 校时下行报文格式 | `gw_new_gen_cmd_payloads.py:_parse_time_sync` | 已实现 | `test_app_28_ids` |
| 表10 | 事件报文格式 | `gw_new_gen_cmd_payloads.py:_parse_event_report` | 已实现 | `test_app_28_ids` |
| 表11 | 事件报文功能码含义 | `gw_new_gen_cmd_payloads.py:_FUNC_CODE_DOWN/_UP` | 已实现 | `test_app_28_ids` |
| 表12 | 停电/上电事件位图方式数据 | `gw_new_gen_cmd_payloads.py:_parse_event_data` | 已实现 | `test_app_28_ids` |
| 表13 | 停电/上电事件地址方式数据 | `gw_new_gen_cmd_payloads.py:_parse_event_data` | 已实现 | `test_app_28_ids` |
| 表14 | 即装即采事件（0x33） | `gw_new_gen_cmd_payloads.py:_parse_event_data` | 已实现 | `test_app_28_ids` |
| 表15 | 设备描述符 → 设备类型 | `gw_new_gen_cmd_payloads.py:_DEVICE_DESC_PREFIXES` / `_device_desc_type` | 已实现 | `test_app_28_ids` |
| 表16 | 通信测试报文格式 | `gw_new_gen_cmd_payloads.py:_parse_comm_test` | 已实现 | `test_app_28_ids`、`test_ext_modes` |
| 表17 | 确认/否认报文格式 | `gw_new_gen_cmd_payloads.py:_parse_confirm_deny` | 已实现 | `test_app_28_ids` |
| 表18 | 开始升级下行报文格式 | `gw_new_gen_cmd_payloads.py:_parse_start_upgrade(dir=0)` | 已实现 | `test_app_28_ids` |
| 表19 | 停止升级下行报文格式 | `gw_new_gen_cmd_payloads.py:_parse_stop_upgrade` | 已实现 | `test_app_28_ids` |
| 表20 | 传输文件数据报文格式 | `gw_new_gen_cmd_payloads.py:_parse_file_transfer` | 已实现 | `test_app_28_ids` |
| 表21 | 查询站点升级状态下行报文格式 | `gw_new_gen_cmd_payloads.py:_parse_query_upgrade_status(dir=0)` | 已实现 | `test_app_28_ids` |
| 表22 | 执行升级下行报文格式 | `gw_new_gen_cmd_payloads.py:_parse_execute_upgrade` | 已实现 | `test_app_28_ids` |
| 表23 | 查询站点信息下行报文格式 | `gw_new_gen_cmd_payloads.py:_parse_query_site_info(dir=0)` | 已实现 | `test_app_28_ids` |
| 表24 | 开始升级上行报文格式 | `gw_new_gen_cmd_payloads.py:_parse_start_upgrade(dir=1)` | 已实现 | `test_app_28_ids` |
| 表25 | 查询站点升级状态上行报文格式 | `gw_new_gen_cmd_payloads.py:_parse_query_upgrade_status(dir=1)` | 已实现 | `test_app_28_ids` |
| 表26 | 查询站点信息上行报文格式 | `gw_new_gen_cmd_payloads.py:_parse_query_site_info(dir=1)` | 已实现 | `test_app_28_ids` |
| 表27 | 信息列表元素数据（元素ID+长度+数据） | `gw_new_gen_cmd_payloads.py:_site_info_elem_value` / `_parse_query_site_info` | 已实现 | `test_app_28_ids` |
| 表28 | 升级状态迁移表 | — | 不适用解析 | 状态机流程表，无线上字段 |
| 表29 | 台区户变关系识别报文格式 | `gw_new_gen_cmd_payloads.py:_parse_district_transformer` | 已实现 | `test_app_28_ids` |
| 表30 | 台区识别 MAC 地址字段（大端） | `gw_new_gen_cmd_payloads.py:_parse_district_transformer` | 已实现 | `test_app_28_ids` |
| 表31 | 台区特征采集启动数据域 | `gw_new_gen_cmd_payloads.py:_parse_district_transformer(collect_type=0x01)` | 已实现 | `test_app_28_ids` |
| 表32 | 台区特征信息告知数据域 | `gw_new_gen_cmd_payloads.py:_parse_district_transformer(collect_type=0x03)` | 已实现 | `test_app_28_ids` |
| 表33 | 工频电压特征信息序列 | `gw_new_gen_cmd_payloads.py:_parse_feature_sequence(feature_type=0x01)` | 已实现 | `test_app_28_ids` |
| 表34 | 工频频率特征信息序列 | `gw_new_gen_cmd_payloads.py:_parse_feature_sequence(feature_type=0x02)` | 已实现 | `test_app_28_ids` |
| 表35 | 工频周期特征信息序列 | `gw_new_gen_cmd_payloads.py:_parse_feature_sequence(feature_type=0x03)` | 已实现 | `test_app_28_ids` |
| 表36 | 台区判别结果信息 | `gw_new_gen_cmd_payloads.py:_parse_district_transformer(collect_type=0x05)` | 已实现 | `test_app_28_ids` |
| 表37 | 精准校时下行报文格式 | `gw_new_gen_cmd_payloads.py:_parse_precise_time_sync` | 已实现 | `test_app_28_ids` |
| 表38 | 查询 ID 信息下行报文格式 | `gw_new_gen_cmd_payloads.py:_parse_query_id_info(dir=0)` | 已实现 | `test_app_28_ids` |
| 表39 | 查询 ID 信息上行报文格式 | `gw_new_gen_cmd_payloads.py:_parse_query_id_info(dir=1)` | 已实现 | `test_app_28_ids` |
| 表40 | 抄控器 CCO 报文格式 | `gw_new_gen_cmd_payloads.py:_parse_meter_controller_cco` | 已实现 | `test_app_28_ids` |
| 表41 | 抄控器数据透传串口转发报文格式 | `gw_new_gen_cmd_payloads.py:_parse_meter_controller_serial` | 已实现 | `test_app_28_ids` |
| 表42 | 分钟采集任务配置下行报文格式 | `gw_new_gen_cmd_payloads.py:_parse_minute_collect_config(dir=0)` | 已实现 | `test_app_28_ids` |
| 表43 | 分钟采集任务配置下行任务配置信息 | `gw_new_gen_cmd_payloads.py:_parse_minute_collect_config(dir=0)` | 已实现 | `test_app_28_ids` |
| 表44 | 分钟采集任务配置上行报文格式 | `gw_new_gen_cmd_payloads.py:_parse_minute_collect_config(dir=1)` | 已实现 | `test_app_28_ids` |
| 表45 | 分钟采集任务数据读取下行报文格式 | `gw_new_gen_cmd_payloads.py:_parse_minute_collect_read(dir=0)` | 已实现 | `test_app_28_ids` |
| 表46 | 分钟采集任务数据读取上行报文格式 | `gw_new_gen_cmd_payloads.py:_parse_minute_collect_read(dir=1)` | 已实现 | `test_app_28_ids` |
| 表47 | 设置从节点功率档次下行报文格式 | —（4-3 表2 未分配对应报文 ID/端口） | 不适用解析 | 协议10 无业务分派入口 |
| 表48 | 查询从节点功率档次下行报文格式 | —（4-3 表2 未分配对应报文 ID/端口） | 不适用解析 | 协议10 无业务分派入口 |
| 表49 | 查询从节点功率档次上行报文格式 | —（4-3 表2 未分配对应报文 ID/端口） | 不适用解析 | 协议10 无业务分派入口 |
| 表50 | 单向业务下发报文格式 | `gw_new_gen_cmd_payloads.py:_parse_single_phase` | 已实现 | `test_app_28_ids` |
| 表51 | 多用户应用聚合帧下行报文格式 | `gw_new_gen_cmd_payloads.py:_parse_multi_user_agg_frame` | 已实现 | `test_app_28_ids` |
| 表52 | 多用户聚合帧内应用层子帧格式 | `gw_new_gen_cmd_payloads.py:_parse_multi_user_agg_frame` | 已实现 | `test_app_28_ids` |
| 表53 | 芯片 ID 信息（24B） | `gw_new_gen_cmd_payloads.py:_parse_chip_id` | 已实现 | `test_app_28_ids` |
| 表54 | 附录 B 抄控器诊断功能（一） | — | 不适用解析 | 诊断功能描述，无线上字段格式 |
| 表55 | 附录 B 抄控器诊断功能（二） | — | 不适用解析 | 诊断功能描述，无线上字段格式 |
| 表56 | 附录 B 抄控器诊断功能（三） | — | 不适用解析 | 诊断功能描述，无线上字段格式 |

## 1.2 检测扩展命令（表2~表5）

| 表号 | 字段/枚举 | 代码位置 | 状态 | 测试函数/断言 |
| --- | --- | --- | --- | --- |
| 表2 | 扩展命令（模式1~15、模式15子模式1~9、模式13安全测试模式1~12） | `gw_new_gen_cmd_payloads.py:_parse_comm_test_ext` / `_parse_newgen_test_data` / `_parse_sec_test_data` | 已实现 | `test_ext_modes`、`test_gw_ext_cmd.py` Test 1~20 |
| 表3 | 加密透传扩展命令 | `gw_new_gen_cmd_payloads.py:_parse_comm_test_ext(mode=13)` | 已实现 | `test_ext_modes`、`test_gw_ext_cmd.py` Test 6/19 |
| 表4 | 安全测试数据域定义（六段长度+内容） | `gw_new_gen_cmd_payloads.py:_parse_sec_test_data` / `_SEC_DATA_SEGS` | 已实现 | `test_ext_modes`、`test_gw_ext_cmd.py` Test 6/19/20 |
| 表5 | 安全测试涉及的数据格式输入输出表 | — | 不适用解析 | 测试用例说明表，非线上字段 |

## 协议10 内 HDC 1.0 兼容分支（非独立协议11入口）

| 项目 | 字段/枚举 | 代码位置 | 状态 | 测试函数/断言 |
| --- | --- | --- | --- | --- |
| HDC 1.0 标准 MAC 帧头 | `agg_flag`/发送帧序号/链路标识符为保留 | `gw_new_gen_parser.py:_parse_mac_std_header(std_version=0)` | 已实现 | `test_std_mac_header_versioning`、`test_parse_levels_and_entries` |
| HDC 1.0 单跳 MAC 帧头 | 消息类型旧表（0 发现列表/1-127 保留/128/129）；byte3 D7 保留 | `gw_new_gen_parser.py:_parse_mac_singlehop_header(std_version=0)` / `SINGLEHOP_MSG_TYPES_V1` | 已实现 | `test_singlehop_header_versioning`、`test_parse_levels_and_entries` |
| HDC 1.0 版本判定 | `FC[12] D[7:4]=0` 选 HDC 1.0，`=1` 选 HDC 2.0 | `gw_new_gen_parser.py:parse_to_table` / `_parse_fc` | 已实现 | `test_version_detection_row`、`test_parse_levels_and_entries` |
