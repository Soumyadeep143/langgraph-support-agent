.PHONY: install test lint eval demo api chat docker clean

install:
	pip install -r requirements-dev.txt

test:
	python -m pytest tests -q

lint:
	ruff check .
	ruff format --check .

eval:
	python evals/run_evals.py

demo:
	python evals/run_evals.py --limit 5
	python -m support_agent.cli ticket --thread demo-1 \
		--message "I was charged twice for ORD-1001, please help"

api:
	uvicorn support_agent.api:app --reload --port 8000

chat:
	python -m support_agent.cli chat --thread local

docker:
	docker compose up --build

clean:
	rm -rf var/*.sqlite var/*.json var/*.jsonl .pytest_cache .ruff_cache **/__pycache__
