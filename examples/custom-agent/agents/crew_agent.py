"""A CrewAI crew as one agent of an orquesta-mesh.

    pip install crewai
    agents/docs.jsonc: {"engine": "command", "command": ["python3", "agents/crew_agent.py"]}

The mesh gives the crew the request (with the requester's state and diff) on stdin;
whatever the crew returns is the answer. For an encargo, write files in the current
directory: they come back to the requester as a diff.
"""
import os
import sys

from crewai import Agent, Crew, Task

request = sys.stdin.read()
writer = Agent(
    role="Technical writer",
    goal="Explain code changes to the people who use them",
    backstory="You write short, exact documentation.",
)
task = Task(
    description=request,
    expected_output="Markdown, ready to paste into the docs.",
    agent=writer,
)
result = Crew(agents=[writer], tasks=[task]).kickoff()

if os.environ.get("MESH_KIND") == "encargo":
    os.makedirs("docs", exist_ok=True)
    with open("docs/CHANGES.md", "a", encoding="utf-8") as fh:
        fh.write(f"\n{result}\n")
print(result)
