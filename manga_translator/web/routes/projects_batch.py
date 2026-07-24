"""项目批量任务 API 路由。

从 projects.py 拆分而来（S1-3.1），负责批量任务的启动、进度查询、取消。
路由注册顺序敏感：`POST /batch/start` 等具体子路径必须先于 lifecycle 的
`/{leaf:path}` 贪婪路由注册，否则会被吞掉。
"""
from __future__ import annotations

import asyncio
import json
import time

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

from ...models.stage import StageSwitch as DomainStageSwitch
from ..schemas import BatchStartRequest, BatchStatus

router = APIRouter(prefix="/api/projects", tags=["projects"])


# ---- V1.1：批量任务端点（Task 9 / 10）----
#
# 路由注册顺序敏感：`POST /batch/start` 等具体子路径必须先于 `POST /{leaf:path}/start`
# 等贪婪路由注册，否则会被 `/{leaf:path}` 吞掉（leaf 误匹配为 "batch"）。
# 故本组路由显式前置到单项目路由之前。


@router.post("/batch/start", status_code=202)
def start_batch(request_body: BatchStartRequest, request_obj: Request) -> dict:
    """批量启动多个叶子文件夹进入流水线（异步排队）。

    返回 202 表示批量任务已接受并排队执行；前端通过
    GET /api/projects/batch/{batch_id}/progress 轮询各 leaf 子状态。

    pipeline_config 仅含 PipelineConfig 字段（ollama_url / model / font_path 等），
    从 BatchStartRequest 中剥离 leaf_paths / stage_switches / pause_after 后传入，
    避免 BatchTaskManager 把这三项当作流水线配置透传给 run_full_pipeline。

    stage_switches 需要从 web 层 pydantic.StageSwitch 转为 domain 层 dataclass
    StageSwitch，因为 run_full_pipeline 内部通过 `switch.enabled` 属性访问字段，
    直接传 dict 会触发 AttributeError；转换后整条链路 BatchTaskManager →
    TaskManager → run_full_pipeline 透传同一份 dataclass 实例。
    """
    batch_task_manager = request_obj.app.state.batch_task_manager
    # model_dump() 后 BatchStartRequest 全部字段扁平化为 dict：
    # PipelineConfig 字段 + leaf_paths + stage_switches + pause_after
    full_dump = request_body.model_dump()
    pipeline_config = {
        k: v
        for k, v in full_dump.items()
        if k not in ("leaf_paths", "stage_switches", "pause_after")
    }
    # pydantic StageSwitch → domain StageSwitch：用 from_dict 解耦字段变化
    domain_switches: dict[str, DomainStageSwitch] | None = None
    if request_body.stage_switches:
        domain_switches = {
            k: DomainStageSwitch.from_dict(v.model_dump())
            for k, v in request_body.stage_switches.items()
        }
    pause_after_dict: dict[str, bool] | None = (
        dict(request_body.pause_after) if request_body.pause_after else None
    )
    batch_id = batch_task_manager.start_batch(
        leaf_paths=request_body.leaf_paths,
        pipeline_config=pipeline_config,
        stage_switches=domain_switches,
        pause_after=pause_after_dict,
    )
    return {"batch_id": batch_id, "total": len(request_body.leaf_paths)}


@router.get(
    "/batch/{batch_id}/progress",
    response_model=BatchStatus,
)
def get_batch_progress(batch_id: str, request: Request) -> BatchStatus:
    """查询批量任务进度。

    返回 BatchStatus（total / done / failed / running / pending + leaf_statuses）。
    batch_id 不存在（已过期或从未创建）返回 404。
    """
    batch_task_manager = request.app.state.batch_task_manager
    status = batch_task_manager.get_batch_status(batch_id)
    if status is None:
        raise HTTPException(status_code=404, detail="批量任务不存在")
    return status


@router.post("/batch/{batch_id}/cancel", status_code=200)
def cancel_batch(batch_id: str, request: Request) -> dict:
    """取消批量任务中尚未完成的 leaf。

    遍历 batch 内 pending / running 的 leaf，调用 TaskManager.cancel 协作式中止；
    已 done / failed / cancelled 的 leaf 跳过保留原状态供进度回顾。
    返回 200 + cancelled 数量；batch_id 不存在或已全部终态返回 404。
    """
    batch_task_manager = request.app.state.batch_task_manager
    if batch_task_manager.get_batch_status(batch_id) is None:
        raise HTTPException(status_code=404, detail="批量任务不存在")
    if not batch_task_manager.cancel_batch(batch_id):
        # batch 存在但无 running / pending leaf 可取消：视为冲突
        raise HTTPException(status_code=409, detail="批量任务无可取消的子任务")
    return {"batch_id": batch_id, "status": "cancelling"}


@router.get("/batch/{batch_id}/events")
async def batch_events(batch_id: str, request: Request):
    """批量任务 SSE 端点：推送 BatchStatus 全量快照。

    V1.17.11：替代前端 2s 短轮询。各 leaf 状态变化时聚合推送，前端用
    EventSource 接收。批量完成（done+failed>=total）后推一次终态快照并退出。

    实现说明：采用 1s 间隔推送聚合状态（而非完整事件驱动聚合），因为
    BatchTaskManager 的状态变化频率低，且批量任务的 SSE 连接数稳定（单连接）。
    BatchTaskManager._run_single 已改事件订阅，状态变化延迟 <= _poll_interval；
    本端点的 1s 间隔与此对齐，完整事件驱动聚合可在后续优化。
    """
    batch_task_manager = request.app.state.batch_task_manager
    # 捕获事件循环引用，供 BatchTaskManager 子线程 _notify 跨线程投递
    batch_task_manager._task_manager._ensure_loop()

    async def event_stream():
        last_ping = time.monotonic()
        while True:
            batch = batch_task_manager.get_batch_status(batch_id)
            if batch is None:
                yield "event: error\ndata: batch not found\n\n"
                break
            yield f"data: {batch.model_dump_json()}\n\n"
            # 终态：所有 leaf 已 done/failed，推完终态快照后退出
            if batch.done + batch.failed >= batch.total:
                break
            await asyncio.sleep(1.0)
            # 心跳保活，防止代理超时断连
            if time.monotonic() - last_ping >= 15:
                yield ": ping\n\n"
                last_ping = time.monotonic()

    return StreamingResponse(event_stream(), media_type="text/event-stream")
