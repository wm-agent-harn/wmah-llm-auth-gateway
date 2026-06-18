import uvicorn


def main() -> None:
    uvicorn.run("llm_auth_gateway.app:create_app", factory=True)


if __name__ == "__main__":
    main()
