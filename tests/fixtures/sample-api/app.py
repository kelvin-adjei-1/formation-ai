def route(path: str) -> tuple[int, dict]:
    if path == "/":
        return 200, {"name": "FormationAI fixture"}
    return 404, {"error": "Not found"}
