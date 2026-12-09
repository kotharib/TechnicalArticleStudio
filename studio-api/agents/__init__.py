from pathlib import Path

# The shared agents live beside studio-api in a source checkout.
shared_agents = Path(__file__).resolve().parents[2] / "backend" / "agents"
if shared_agents.is_dir():
    __path__.append(str(shared_agents))
