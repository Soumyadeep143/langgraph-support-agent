.PHONY: install test eval demo api chat clean

install:
	pip install -r requirements.txt

test:
	python -m pytest tests -q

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

clean:
	rm -rf var/*.sqlite var/*.json var/*.jsonl .pytest_cache **/__pycache__
