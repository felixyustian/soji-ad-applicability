.PHONY: install fetch sections extract models reference evaluate test all

install:
	pip install -r requirements.txt

fetch:            ## download both AD PDFs, hash them, cache the text layer
	python -m adx.cli fetch

sections:         ## print exactly what the LLM will see (no API key needed)
	python -m adx.cli sections

extract:          ## LLM structuring step -> rules/*.json  (needs an API key)
	python -m adx.cli extract --provider $(or $(PROVIDER),gemini) --runs $(or $(RUNS),3) $(if $(MODEL),--model $(MODEL),)

models:           ## list the models this API key can actually call today
	python -m adx.cli models

reference:        ## rebuild the committed reference rules (no API key needed)
	python -m scripts.build_reference_rules

evaluate:         ## run the test matrix -> out/results.md
	python -m adx.cli evaluate

test:
	python -m pytest tests/ -q

all: reference evaluate test
