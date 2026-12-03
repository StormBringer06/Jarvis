"""Manual legacy router evaluation; test discovery must never run local inference."""

def main():
    from router import select_project

    tasks = [
        "Improve the multi-agent orchestration in Jarvis.",
        "Add expense categorisation to my budgeting app.",
        "What is the capital of France?"
    ]

    for task in tasks:
        project = select_project(task)

        print("\nTask:", task)
        print(
            "Selected project:",
            project["name"] if project else "General"
        )


if __name__ == "__main__":
    main()
