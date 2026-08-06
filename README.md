# Semantic Caching Layer for LLM APIs (Groq Edition)

A drop-in caching proxy for the Groq API. Detects semantically similar prompts
and serves cached responses instantly, cutting latency and cost on repeat queries.

## Quick start
```
cp .env.example .env   # fill in GROQ_API_KEY and OPENAI_API_KEY
docker-compose up --build
```

See PRD and Roadmap docs for full requirements and build sequencing.
