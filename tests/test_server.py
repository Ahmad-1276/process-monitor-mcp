import os

from process_monitor_mcp import server

def test_list_processes():
    result = server.list_processes(limit=3)
    assert result["success"] is True
    assert len(result["data"]["processes"]) <= 3

def test_search_and_details():
    assert server.search_processes("python")["success"] is True
    result = server.get_process_details(os.getpid())
    assert result["success"] is True
    assert result["data"]["pid"] == os.getpid()

def test_tree():
    result = server.get_process_tree(os.getpid())
    assert result["success"] is True

def test_terminate_requires_confirmation():
    result = server.terminate_process(os.getpid(), confirm=False)
    assert result["success"] is False
