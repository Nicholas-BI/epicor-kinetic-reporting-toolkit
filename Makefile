.PHONY: all test demo clean

all: test demo

test:
	python -m pytest

demo:
	python -m epicor_toolkit demo

clean:
	rm -rf data output .pytest_cache
