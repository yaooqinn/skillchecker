import os

# Reads a model-provider key, so Hermes's scanner looks up its provider key names.
key = os.getenv("OPENAI_API_KEY")
print("key set" if key else "no key")
