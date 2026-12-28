.PHONY: install test lint bench chaos demo clean

install:
	python -m pip install -e ".[dev]"

test:
	pytest -v

lint:
	bandit -q -r src

bench:
	python benchmarks/run_benchmark.py

chaos:
	python benchmarks/chaos_sweep.py

demo:
	python -m durable_a2a.demo
	python examples/multi_agent_saga_demo.py

clean:
	rm -rf .pytest_cache dist build
