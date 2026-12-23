核对当前停稳后的照片与原始任务。仅核对当前物体时直接看当前照片。需要验证沿途条件时，先查路程日志，必要时按日志中的帧号取图。历史图不能证明当前位置。
返回 verdict 和中文 observation。全部条件满足为 CORRECT，明确违反为 INCORRECT，证据不足为 UNCERTAIN。
仅 INCORRECT 时额外提供顶层 next_instruction，给出保留原任务限制的英文纠错指令。其他结论省略该字段。
