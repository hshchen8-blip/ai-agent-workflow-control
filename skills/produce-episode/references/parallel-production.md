# 并行生产与汇合（2026-10-10 用户授权）

整期授权范围内，默认按依赖推进，不等 Blender 渲染完再开始歌曲、素材、字幕、音频和封面。此规则替代旧的“所有步骤串行”和“COVER 必须在成片审阅后制作”。总控仍由当前主模型负责，不因此启用 subagent。已有批准测试不回溯重制。

## 分支与开始条件

| 分支 | 何时开始 | 动画渲染期间可做的工作 | 汇合条件 |
|---|---|---|---|
| 角色动画 | 台本、实际配音及相关资产已批准 | 导演 → Blender 装配 → PRE_RENDER_CHECK → 锁定候选工程 → 后台渲染 | 全部要求镜头/帧存在、技术 QC 通过；不能只看进程 exit 0 |
| 新闻素材 | 台本通过即可编排；全长输出绑定批准 voice_timing | 官方图/视频与动画素材规划、素材审核、逐句覆盖检查；获资源后输出素材带 | 全长覆盖、真实消费报告、素材批准；若素材是 Blender 场景内输入，必须在该场景渲染前锁定 |
| 歌曲 / MG | 主新闻与事实冻结且台本通过 | 歌词创作/审核；具体付费请求获批后远程生成；试听选歌；LRC/实际演唱对齐；默认融合 MG 编排、人物表情包与资产检查 | 选定歌曲、实际歌词时间线、融合 MG 完成及原有审核；本机 GPU MG 渲染排队 |
| 字幕 / 包装 | 批准配音时间轴；镜头布局/AR 锚点需已有导演/装配交接 | 语义分段、字幕文件、原版消息框 cue、AR cue、大屏装配计划 | 最终合成后检查真实字幕、消息框、AR 和素材可见性；文件存在不算画面出现 |
| 音频 | 批准配音与包装时间轴 | 开场音乐、节目 BGM、退场对白包络/结束音乐的分轨准备；选歌后加入 SONG | 五类音轨实际消费审计，按实际退场结束帧静音，最终试听；不能用准备好的分轨宣称完整混音 |
| 封面 / 文案 | 确定标题、副标题、期号和批准模板 | 真实生成双版封面、技术检查、人工封面审阅；简介/来源/标签草案 | 封面可提前批准，不继承成片批准；依赖最终画面截图的封面须等待该画面；章节时间戳在最终剪辑锁定后生成 |

台本先通过后各支线才能正式消费；歌词可更早探索，但不得把探索稿当批准台本/计划。配音通过后锁定统一秒级时钟，导演及各时间线支线一起推进。封面只依赖确定的标题字段、模板和底图，不依赖完整渲染。内容/标题尚未确定时，做草案，不伪造最终批准。

## 本机资源与后台任务

- 当前 RTX 4060 Laptop 8 GB：`LOCAL_GPU` 同时只允许一个重任务。Blender 正式渲染占用期间，不并跑本地 TTS、Demucs、第二个 Blender、GPU 素材渲染或 Remotion/ANGLE 全片渲染。远程生成、文字创作、Pillow 封面、JSON/字幕/素材检查可继续。
- `BLENDER_WRITE` 与渲染互斥：正式渲染读锁定候选 `.blend`，记录源 SHA、执行器/参数、预检和镜头清单。当前主模型是唯一 Blender 写入者；不通过 MCP 改正在渲染的源场景。修改候选须新版本，重审受影响依赖。
- `CPU_HEAVY` 默认在本机动画渲染期间排队，避免编码、解码或分离任务抢 CPU/磁盘；有代表性实测证明不影响吞吐后，可记录依据并显式开放一个有线程上限的任务。素材 executor 实際资源类型须检查，不能把 Remotion 渲染默认为 CPU 轻任务。`CPU_LIGHT` / `REMOTE` 可与渲染重叠。
- 长任务用实际存在的执行器后台启动，统一保存 PID/日志/输入 SHA/预期产物/启动参数。启动、超时、退出码、产物及基础 QA 由确定性 wrapper 处理；不会创建此 wrapper 的工具不得声称已经支持后台自动恢复。不要逐帧轮询，也不要因渲染运行中就结束整个已授权生产。
- 每次阶段完成或真实审批返回，重新计算依赖及资源，启动下一个合法任务。某支线等待歌词、选歌或素材审核时，只暂停它和其依赖任务；其他已授权分支继续。用户 `stop_before=BLENDER_RENDER` 保留旧语义：完成渲染前交接即停，不借并行规则继续到更下游。

## 汇合与版本保护

`ASSEMBLY` 等待动画帧、全长素材带、字幕/包装、完整音频和歌词 MG 全部技术交接；按剪辑 Skill 验证实际消费，不拿预览、文件名或进程成功代替完整性。之后完成整片 QC/人工审阅。`DELIVERY` 汇合已批准成片、已批准封面及审核通过的发布文案，生成最终章节/哈希交付；发布授权单独保留。

所有分支绑定同一 ApprovedEpisodePlan / FactFreeze / ScriptPackage，时间线支线另绑定同一批准配音与包装时钟。最终汇合重新核对路径/SHA/版本，拒绝混用旧素材。配音变更使导演、动画、素材时序、字幕、音频及合成失效；封面只在自己的标题/底图/模板等输入变化时失效，新闻事实/歌词不因镜头重渲染失效。这里只规定 Agent 的失效处理，未实现自动缓存传播器。

## 可执行排程检查

`scripts/plan_parallel_work.py` 是只读依赖/资源计算器，不启动进程、不写 Framework EpisodeState、不验证或生成 Human APPROVED。输入是总控已经核对执行证据/哈希/审批范围后的局部快照：

```json
{
  "stages": {"SCRIPT": "COMPLETE", "VOICE": "COMPLETE", "DIRECTOR": "COMPLETE", "BLENDER_ASSEMBLY": "COMPLETE", "PRE_RENDER": "COMPLETE", "BLENDER_RENDER": "RUNNING"},
  "gates": {"SCRIPT_APPROVAL": {"status": "APPROVED", "evidence_ref": "existing_script_approval.json"}, "VOICE_APPROVAL": {"status": "APPROVED", "evidence_ref": "existing_voice_approval.json"}},
  "stop_before": null,
  "resource_overrides": {},
  "allow_cpu_heavy_during_render": false
}
```

路径相对快照所在目录；APPROVED 没有可读的证据文件时不放行，但文件存在也不能代替调用者核对审批内容/资产版本。只有技术交接有效的阶段才投影为 `COMPLETE`，不能从产物存在推断。未列出的阶段视为 `PENDING`；只接受 PENDING/RUNNING/COMPLETE/FAILED/STALE。资源 override 只能在检查实际 executor 后填写，保存检查依据到 handoff；工具不负责发现渲染器。输出 `ready`（可调度）、`waiting`（依赖/审批/资源）、`running` 和资源占用；同一重资源的 ready 列表会预留资源，不能把两个互斥任务一起派发。REMOTE 表示资源特征，不表示已获外部/付费授权。

本计算器覆盖事实冻结后的生产分支，`FACT_FREEZE: COMPLETE` 是台本起草的上游条件，采集／选题／冻结仍由原有模块执行。`TITLE_CONFIRMED` 复用现有台本标题或用户标题修订的确认记录，不增加一道人工 Gate。局部快照的 COMPLETE 不是 Framework 状态迁移。

```powershell
python -X utf8 "skills/produce-episode/scripts/plan_parallel_work.py" --state "<run>/parallel_state.json" --out "<run>/parallel_plan.json"
```

排程计算已实现；全链自动 executor、进程管理器与自动失效传播仍未实现。实际生产由总控调用各现有模块，后台 wrapper 未验证前如实记录缺口。并行缩短的是总墙钟时间，不改变单帧速度；估算应按最长分支加汇合/QC，不能直接把所有耗时相加，也不能承诺未实测的节省幅度。
