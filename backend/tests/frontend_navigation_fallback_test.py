from app.frontend_navigation import should_serve_spa_navigation


def test_task_list_browser_navigation_serves_spa():
    assert should_serve_spa_navigation(
        method="GET",
        path="/tasks",
        accept="text/html,application/xhtml+xml",
    )


def test_task_detail_browser_navigation_serves_spa():
    assert should_serve_spa_navigation(
        method="GET",
        path="/tasks/task-123/",
        accept="text/html",
    )


def test_task_api_request_keeps_json_route():
    assert not should_serve_spa_navigation(
        method="GET",
        path="/tasks",
        accept="application/json, text/plain, */*",
    )


def test_non_task_navigation_and_writes_are_not_intercepted():
    assert not should_serve_spa_navigation(
        method="GET",
        path="/works",
        accept="text/html",
    )
    assert not should_serve_spa_navigation(
        method="POST",
        path="/tasks",
        accept="text/html",
    )
