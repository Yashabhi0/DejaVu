# Controlled Semantic Similarity Threshold Benchmark Report

**Executed:** 2026-08-16 14:49:25  
**Embedding Model:** `all-MiniLM-L6-v2`  
**Canonical Seed Prompt:** `What is the capital of France?`  

---

## 1. Summary Comparison Table

| Threshold | Semantic Hits (3 total) | Semantic Misses (3 total) | False Hits (Unrelated) | Precision / Safety |
| :--- | :--- | :--- | :--- | :--- |
| **0.94** | 1 | 2 | 0 | SAFE (High Precision) |
| **0.93** | 1 | 2 | 0 | SAFE (High Precision) |
| **0.92** | 2 | 1 | 0 | SAFE (High Precision) |
| **0.91** | 3 | 0 | 0 | SAFE (High Precision) |
| **0.90** | 3 | 0 | 0 | SAFE (High Precision) |

---

## 2. Detailed Evaluation Per Threshold

### Threshold: `0.94`

| Prompt | Category | Cosine Similarity | Classification Result |
| :--- | :--- | :--- | :--- |
| `What is the capital of France?` | `canonical` | `1.0000` | **SEED** |
| `Which city is the capital of France?` | `equivalent` | `0.9416` | **HIT** |
| `Can you tell me the capital city of France?` | `equivalent` | `0.9179` | **MISS** |
| `What city serves as France's capital?` | `equivalent` | `0.9241` | **MISS** |
| `What is the capital of Germany?` | `unrelated` | `0.6632` | **MISS** |
| `What is Python?` | `unrelated` | `0.1668` | **MISS** |
| `How does photosynthesis work?` | `unrelated` | `0.0639` | **MISS** |

- **Semantic Hit Rate:** `33.3%`
- **False Positive Count:** `0`
- **Safety Status:** `SAFE (High Precision)`

### Threshold: `0.93`

| Prompt | Category | Cosine Similarity | Classification Result |
| :--- | :--- | :--- | :--- |
| `What is the capital of France?` | `canonical` | `1.0000` | **SEED** |
| `Which city is the capital of France?` | `equivalent` | `0.9416` | **HIT** |
| `Can you tell me the capital city of France?` | `equivalent` | `0.9179` | **MISS** |
| `What city serves as France's capital?` | `equivalent` | `0.9241` | **MISS** |
| `What is the capital of Germany?` | `unrelated` | `0.6632` | **MISS** |
| `What is Python?` | `unrelated` | `0.1668` | **MISS** |
| `How does photosynthesis work?` | `unrelated` | `0.0639` | **MISS** |

- **Semantic Hit Rate:** `33.3%`
- **False Positive Count:** `0`
- **Safety Status:** `SAFE (High Precision)`

### Threshold: `0.92`

| Prompt | Category | Cosine Similarity | Classification Result |
| :--- | :--- | :--- | :--- |
| `What is the capital of France?` | `canonical` | `1.0000` | **SEED** |
| `Which city is the capital of France?` | `equivalent` | `0.9416` | **HIT** |
| `Can you tell me the capital city of France?` | `equivalent` | `0.9179` | **MISS** |
| `What city serves as France's capital?` | `equivalent` | `0.9241` | **HIT** |
| `What is the capital of Germany?` | `unrelated` | `0.6632` | **MISS** |
| `What is Python?` | `unrelated` | `0.1668` | **MISS** |
| `How does photosynthesis work?` | `unrelated` | `0.0639` | **MISS** |

- **Semantic Hit Rate:** `66.7%`
- **False Positive Count:** `0`
- **Safety Status:** `SAFE (High Precision)`

### Threshold: `0.91`

| Prompt | Category | Cosine Similarity | Classification Result |
| :--- | :--- | :--- | :--- |
| `What is the capital of France?` | `canonical` | `1.0000` | **SEED** |
| `Which city is the capital of France?` | `equivalent` | `0.9416` | **HIT** |
| `Can you tell me the capital city of France?` | `equivalent` | `0.9179` | **HIT** |
| `What city serves as France's capital?` | `equivalent` | `0.9241` | **HIT** |
| `What is the capital of Germany?` | `unrelated` | `0.6632` | **MISS** |
| `What is Python?` | `unrelated` | `0.1668` | **MISS** |
| `How does photosynthesis work?` | `unrelated` | `0.0639` | **MISS** |

- **Semantic Hit Rate:** `100.0%`
- **False Positive Count:** `0`
- **Safety Status:** `SAFE (High Precision)`

### Threshold: `0.90`

| Prompt | Category | Cosine Similarity | Classification Result |
| :--- | :--- | :--- | :--- |
| `What is the capital of France?` | `canonical` | `1.0000` | **SEED** |
| `Which city is the capital of France?` | `equivalent` | `0.9416` | **HIT** |
| `Can you tell me the capital city of France?` | `equivalent` | `0.9179` | **HIT** |
| `What city serves as France's capital?` | `equivalent` | `0.9241` | **HIT** |
| `What is the capital of Germany?` | `unrelated` | `0.6632` | **MISS** |
| `What is Python?` | `unrelated` | `0.1668` | **MISS** |
| `How does photosynthesis work?` | `unrelated` | `0.0639` | **MISS** |

- **Semantic Hit Rate:** `100.0%`
- **False Positive Count:** `0`
- **Safety Status:** `SAFE (High Precision)`
