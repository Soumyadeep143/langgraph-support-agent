.PHONY: install test coverage lint typecheck eval demo api chat smoke ready precommit docker clean

install:
	pip install -r requirements-dev.txt

test:
	python -m pytest tests -q

coverage:
	python -m pytest tests --cov=support_agent --cov-report=term-missing

lint:
	python -m ruff check .
	python -m ruff format --check .

typecheck:
	python -m mypy

eval:
	python evals/run_evals.py

demo:
	python evals/run_evals.py --limit 5
	python -m support_agent.cli ticket --thread demo-1 \
		--message "I was charged twice for ORD-1001, please help"

api:
	python -m uvicorn support_agent.api:app --reload --port 8000

chat:
	python -m support_agent.cli chat --thread local

smoke:
	python scripts/smoke.py

# Every gate this project declares, over the scope it declares, in release order:
# ruff check and format, mypy strict, pytest with the coverage floor, the frontend
# build, the artifact scan plus its proof, and the console suite against the built
# artifact. Prints HEAD, the artifact hashes and one row per step.
ready:
	python scripts/ready.py

precommit:
	pre-commit run --all-files

docker:
	docker compose up --build

clean:
	rm -rf var/*.sqlite var/*.json var/*.jsonl .pytest_cache .ruff_cache .mypy_cache .coverage
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
