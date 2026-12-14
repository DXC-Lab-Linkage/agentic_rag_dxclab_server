"""Agentic RAG agent"""

import asyncio
import json
import logging
import os
import time
import traceback
from uuid import uuid4

from dotenv import load_dotenv
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from langchain_core.messages import HumanMessage

from src.routers.agentic_rag.message_utils import MsgUtils
from src.schemas.app_schemas import ChatModel

from .utils.constants import (
    CHAT_THREAD_TTL_SEC,
    DEFAULT_ASK_AGENT_RATE_LIMIT,
    DEFAULT_ASK_AGENT_RATE_WINDOW_SEC,
    MAX_CHAT_THREADS,
    REST_API_403_ERROR,
    REST_API_429_ERROR,
    REST_API_500_ERROR,
)
from .utils.csrf_utils import check_csrf
from .utils.log_dev import LogDev
from .utils.rate_limit import RateLimiter
from .utils.thread_registry import ThreadRegistry

load_dotenv()


def get_positive_int_env(name: str, default: int) -> int:
    """Read a positive integer from an environment variable. Stop the app if the value is invalid."""
    value = os.getenv(name, "").strip()
    if not value:
        return default
    try:
        number = int(value)
    except ValueError:
        number = 0
    if number < 1:
        raise RuntimeError(f"{name} must be a positive integer, but got '{value}'.")
    return number


log = LogDev()
# Each client IP address can start the agent at most ASK_AGENT_RATE_LIMIT times
# in ASK_AGENT_RATE_WINDOW_SEC seconds.
rate_limiter = RateLimiter(
    get_positive_int_env("ASK_AGENT_RATE_LIMIT", DEFAULT_ASK_AGENT_RATE_LIMIT),
    get_positive_int_env("ASK_AGENT_RATE_WINDOW_SEC", DEFAULT_ASK_AGENT_RATE_WINDOW_SEC),
)
thread_registry = ThreadRegistry(MAX_CHAT_THREADS, CHAT_THREAD_TTL_SEC)

msg_util = MsgUtils()
PY_FILE_NAME = "[src/routers/ask_agent.py]: "
router = APIRouter()
ENABLE_LOG_DEV = os.getenv("ENABLE_LOG_DEV", "False").lower() == "true"

# https://langchain-ai.github.io/langgraph/concepts/streaming/#streaming-graph-outputs-stream-and-astream
# https://langchain-ai.github.io/langgraph/how-tos/streaming-specific-nodes/


async def exec_graph(request: ChatModel, req: Request):
    """
    Execute graph of Langgraph

    Args:
      request (ChatModel): The current ChatModel object.
      request (Request): The current request object.
    Returns:
      answer: str
    """

    input_data = {
        "messages": [HumanMessage(content=request.user_request)],
        "turn": 1,
        "request": "",
        "rev_request": "",
        "plan": "",
        "plan_status": [],
        "plan_over": False,
        "plan_exec": "",
    }
    config = {"recursion_limit": 400, "configurable": {"thread_id": request.chat_id}}
    # Record the start time
    start_time = time.time()
    # Agent responds
    try:
        graph_app = req.app.state.graph_app
        answer = await graph_app.ainvoke(input_data, config=config)
    except Exception as err:
        print(err)
        raise Exception(err)
    # Record the end time of the process
    end_time = time.time()
    # Calculate elapsed time
    elapsed_time = end_time - start_time
    log.print("\n===== Final answer =====")
    log.print("-- **Conversation hisory** --")
    msg_history = msg_util.get_pure_msg(answer["messages"])
    log.print(msg_history)
    log.print("\n-- **Answer** --")
    latest_ai_msg = msg_util.get_latest_ai_tool_msg(answer["messages"])
    log.print(latest_ai_msg)
    log.print("-- Elapsed time --")
    log.print("{:.1f}".format(elapsed_time))
    return answer


async def exec_graph_stream(request: ChatModel, req: Request):
    """
    Execute graph of Langgraph in stream mode

    Args:
      request (ChatModel): The current ChatModel object.
      request (Request): The current request object.
    """

    input_data = {
        "messages": [HumanMessage(content=request.user_request)],
        "turn": 1,
        "request": "",
        "rev_request": "",
        "plan": "",
        "plan_status": [],
        "plan_over": False,
        "plan_exec": "",
    }

    config = {"recursion_limit": 400, "configurable": {"thread_id": request.chat_id}}
    start_time = time.time()
    # The complete message is stored at the end of the Streaming messages
    last_comp_message = ""
    # Stays None if the graph streams no message
    message = None
    try:
        graph_app = req.app.state.graph_app
        async for mode, chunk in graph_app.astream(
            input_data, config, stream_mode=["messages", "custom", "updates"]
        ):
            if mode == "messages":
                message, meta = chunk
                # Stream messages.
                langgraph_node = meta.get("langgraph_node")
                if (
                    langgraph_node == "create_final_answer"
                    or langgraph_node == "ans_llm_solo"
                    or langgraph_node == "ask_human"
                ):
                    if ENABLE_LOG_DEV:
                        print(message.content, end="", flush=True)
                    data = {"type": "msg", "content": message.content}
                    yield f"{json.dumps(data)}\n\n"
            elif mode == "updates":
                pass
            elif mode == "custom":
                custom_event = chunk
                data = {"type": "custom", "content": custom_event}
                yield f"{json.dumps(data)}\n\n"
        # Get the complete message stored at the end of messages
        if message is not None and isinstance(message.content, str):
            last_comp_message = message.content[1:-1]
        else:
            logging.warning(f"{PY_FILE_NAME}The agent returned no message.")
        sanitized_answer = last_comp_message
        data = {"type": "final_msg", "content": sanitized_answer}
        yield f"{json.dumps(data)}\n\n"
    except Exception as err:
        # Details (error message, traceback) are written only to the server log.
        # The client gets a fixed message and an ID to find the log entry.
        error_id = uuid4().hex[:12]
        logging.error(
            f"{PY_FILE_NAME}Agent error. error_id={error_id} "
            f"type={type(err).__name__} message={err}\n{traceback.format_exc()}"
        )
        data = {
            "type": "error",
            "content": "Error: An error occurred while running the Agent.",
            "error_id": error_id,
        }
        yield f"{json.dumps(data)}\n\n"
        # End the stream normally. Raising here would cut the connection,
        # and the front end would move to the error page before showing the message.
        return
    end_time = time.time()
    elapsed_time = end_time - start_time
    log.print("\n-- Elapsed time --")
    elapsed_str = f"Elapsed time:" + "{:.1f}".format(elapsed_time) + "(s)"
    log.print(elapsed_str)
    data = {"type": "custom", "content": elapsed_str}
    yield f"{json.dumps(data)}\n\n"


async def release_old_threads(chat_id: str, req: Request):
    """
    Record that the chat_id is used, and delete the conversation history of old chats.

    The history is kept in memory (MemorySaver), so it is limited by the number of chats and by the time since last use.

    Args:
      chat_id (str): chat_id of the current request.
      req (Request): The current request object.
    """
    await delete_threads(req.app.state.graph_app, thread_registry.touch(chat_id))


async def delete_threads(graph_app, chat_ids: list[str]):
    """Delete the conversation history of the chat_ids from the checkpointer (MemorySaver)."""
    for old_id in chat_ids:
        try:
            await graph_app.checkpointer.adelete_thread(old_id)
        except Exception as err:
            logging.error(f"Error: [/api/ask_agent] failed to delete old thread: {err}")


async def expire_threads_periodically(graph_app, interval_sec: float):
    """
    Delete expired conversation history at regular intervals.

    Without this, old history is deleted only when a new request comes in,
    so it would stay in memory while nobody uses the app.
    """
    while True:
        await asyncio.sleep(interval_sec)
        await delete_threads(graph_app, thread_registry.expire())


@router.post("/api/ask_agent")
async def ask_agent(request: ChatModel, req: Request):
    try:
        check_csrf(req)
    except Exception as err:
        print(f"{PY_FILE_NAME}{err}")
        raise err
    # Reject chat_ids that were not issued to this session by get_chat_id.
    if request.chat_id not in req.session.get("chat_ids", []):
        logging.error("Error: [/api/ask_agent] chat_id not issued to this session.")
        raise HTTPException(status_code=403, detail=REST_API_403_ERROR)
    # Limit how often one client can start the agent (each call runs many LLM/search calls).
    client_key = req.client.host if req.client else "unknown"
    if not rate_limiter.allow(client_key):
        logging.error(f"Error: [/api/ask_agent] rate limit exceeded. client={client_key}")
        raise HTTPException(status_code=429, detail=REST_API_429_ERROR)
    await release_old_threads(request.chat_id, req)
    try:
        # No "await" because of an asynchronous generator.
        generator = exec_graph_stream(request, req)
        return StreamingResponse(generator, media_type="text/event-stream")
    except Exception as err:
        logging.error(f"Error: [/api/ask_agent] {err} Internal server error.")
        raise HTTPException(status_code=500, detail=REST_API_500_ERROR)
