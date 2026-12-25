# 镜头映射与按机位渲染

本规则修复已发生的“素材段落回双人机位”和“只写剔除计划却仍整场渲染”。用于新生产或明确授权的镜头修订，不原地改已批准历史台本。

## 台本到实际相机

`MATERIAL_ON_SCREEN` 必须显式选择：`camera_intent=screen_cut` 为固定大屏直切；`camera_intent=cohost_screen` 为有意安排的双人同框边看边聊。新稿默认选择符合内容需要的明确意图，禁止用一段自由描述代替标记，也禁止缺失时静默回退主镜头。`screen_cut` 对应 `CAM_SCREEN_CUT_43`；旧剪辑名 `CAM_PUSH_SCREEN` 仅作固定机位别名，不代表推镜。

`CHARACTER_FULL` 有 focus 时映射对应主持近景，无 focus 时才用双人主镜头。`MATERIAL_FULL` 为二维素材全屏。中段大屏无 PUSH，退场保留既有 EXIT_PUSH。

台本 validator、`episode_assembly/build_edit_plan.py` 和实际动画编译器都调用 `camera_render/camera_contract.py`。缺意图、错机位、漏覆盖或中段误加推镜均为 ERROR，不交给 warning 或后续口头解释。脚本与时间轴必须通过共享工具生成镜头清单，禁止临时 Python 字典重新实现 camera mapping。

## 渲染入口与证据

1. 用当前有效脚本、剪辑计划、动画编译清单生成任务：

   `python camera_contract.py plan --script <script> --edit-plan <edit-plan> --animation-manifest <manifest> --out <render-jobs.json>`

2. PRE_RENDER 的 `pre_render_check.json` 必须绑定 `camera_render_plan: {"path":"绝对路径", "sha256":"实际SHA"}`。总控自动校验输入哈希、相机映射、计划可重建一致性。缺文件不能通过 PRE_RENDER。
3. 固定机位环境底板各渲一次；近景只渲对应主持前景；固定大屏不生成双方人物前景任务，屏幕视频由剪辑合成。退场移动相机逐帧渲染，不能复用一个固定底板。动作/口型时钟不因画外剔除而停止。
4. 每个 Blender 作业使用 `camera_render/blender_render_shot.py -- --plan <render-jobs.json> --job <job_id> --out <frames-dir>`。入口核对编译工程/manifest/当前主场景 SHA，锁定实际相机，隐藏画外主持网格，并执行 SceneOnce 底板/前景流程。保留 rig/Empty/约束，必要阴影依赖可显式列入 `shadow_only_dependencies`，它们对相机不可见。剔除后的遮挡、阴影和反射观感仍须预览验收。`PARTIAL_TEST` 工程只能显式 `--preview` 且范围覆盖对应作业。
5. 正式规格 1920×1080、30 fps、32采样、RT/FastGI 开启，关闭 persistent_data，保留阴影；同机 GPU 重任务串行。不能用降正式质量代替分层优化。纯观感诊断可另有预览设置，但必须标明诊断例外，不能作为正式 BLENDER_RENDER 完成证据。
6. 每个作业实际完成后产生 `render_receipt.json`，记录相机、隐藏网格、实际画外仍可见数、输出文件 SHA 和源计划绑定。运行 `camera_contract.py collect --plan <render-jobs.json> --frames <frames-dir>` 汇总。BLENDER_RENDER 总控 validator 要求完整、相机正确、画外主持仍可见数为零、文件哈希/帧数匹配的收据；只有目录、计划JSON或日志都不能冒充渲染完成。

交付统计分开报告：实际输出机位数、分段数、连续同画面合并后的镜头数、切换次数、大屏次数与时长。主镜头仅被退出轨迹引用时不另算输出机位。背景可跨语言复用；人物口型不因共用时钟而自动视为同一份媒体。

主场景升级后旧编译工程和 render plan 的 SHA 绑定会失效，应重建输入，不能只改旧清单的哈希。编译器若部署在 worktree，先按项目入口解析真实路径；独立工具快照也必须保留并执行本契约检查。
