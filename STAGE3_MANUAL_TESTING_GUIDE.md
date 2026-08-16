# Stage 3 Manual Testing Guide

This guide provides exact PowerShell commands to test each Stage 3 requirement (FR3.1–FR3.5).

## Prerequisites

1. **Virtual environment activated** in the project root:
   ```powershell
   .\.venv\Scripts\Activate.ps1
   ```

2. **Redis running** on localhost:6379 (or via Docker):
   ```powershell
   docker run -d -p 6379:6379 redis:latest
   ```

3. **.env file configured** with:
   ```
   GROQ_API_KEY=<your-test-key>
   REDIS_URL=redis://localhost:6379
   SIMILARITY_THRESHOLD_DEFAULT=0.95
   CACHE_TTL_DEFAULT_SECONDS=86400
   CACHE_TTL_SHORT_SECONDS=3600
   ```

4. **Backend server running**:
   ```powershell
   uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
   ```

---

## Test Summary

| FR | Test | Command |
|---|---|---|
| 3.1 | TTL Classification | [Test TTL Behavior](#fr31-ttl-rule-based-classifier) |
| 3.2 | Cache Invalidation | [Test Invalidation](#fr32-cache-invalidation) |
| 3.3 | Threshold GET/SET | [Test Threshold](#fr33-threshold-tuning) |
| 3.4 | Adaptive Thresholds | [Test Adaptive Rules](#fr34-rule-based-adaptive-thresholds) |
| 3.5 | Redis Locking | [Test Concurrent Misses](#fr35-in-flight-redis-locking) |

---

## FR3.1 — TTL Rule-Based Classifier

### Overview
The TTL classifier identifies volatile prompts (current news, weather, prices) and assigns them a shorter TTL than stable prompts (general knowledge, code explanations).

### Test Steps

**Step 1: Verify stable prompts receive default TTL (86400s)**

```powershell
# Make a request with a stable prompt
$body = @{
    model = "llama3-8b-8192"
    messages = @(
        @{ role = "user"; content = "Explain how quicksort works." }
    )
} | ConvertTo-Json

curl -X POST http://localhost:8000/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d $body

# Check the cached entry in Redis
redis-cli
> SCAN 0 MATCH "dejavu_cache_v1:*" COUNT 10
> HGETALL "dejavu_cache_v1:<cache_key>"
# Verify ttl_seconds = 86400
```

**Step 2: Verify volatile prompts receive short TTL (3600s)**

```powershell
# Make a request with a volatile prompt (temporal)
$body = @{
    model = "llama3-8b-8192"
    messages = @(
        @{ role = "user"; content = "What is the current Bitcoin price today?" }
    )
} | ConvertTo-Json

curl -X POST http://localhost:8000/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d $body

# Check the cached entry — should have ttl_seconds = 3600
redis-cli
> SCAN 0 MATCH "dejavu_cache_v1:*" COUNT 10
> HGETALL "dejavu_cache_v1:<cache_key>"
# Verify ttl_seconds = 3600 (short TTL)
```

**Step 3: Verify code prompts are cached with default TTL**

```powershell
# Code-heavy prompts should be stable
$body = @{
    model = "llama3-8b-8192"
    messages = @(
        @{ role = "user"; content = "What does this Python function do?`n\`\`\`python`ndef fibonacci(n): return n if n <= 1 else fibonacci(n-1) + fibonacci(n-2)`n\`\`\`" }
    )
} | ConvertTo-Json

curl -X POST http://localhost:8000/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d $body

# Verify ttl_seconds = 86400
redis-cli
> HGETALL "dejavu_cache_v1:<cache_key>"
```

**Expected Results:**
- ✓ Stable prompts → `ttl_seconds = 86400`
- ✓ Volatile prompts (with "today", "current", "price", "weather", "news", etc.) → `ttl_seconds = 3600`
- ✓ Code-heavy prompts → `ttl_seconds = 86400`

---

## FR3.2 — Cache Invalidation

### Overview
Two new admin endpoints allow invalidating individual cache entries or clearing the entire cache.

### Test Steps

**Step 1: Populate the cache**

```powershell
# Create a few cache entries
$prompts = @(
    "What is Python?",
    "Explain recursion.",
    "How does a binary search tree work?"
)

foreach ($prompt in $prompts) {
    $body = @{
        model = "llama3-8b-8192"
        messages = @(
            @{ role = "user"; content = $prompt }
        )
    } | ConvertTo-Json
    
    curl -X POST http://localhost:8000/v1/chat/completions `
      -H "Content-Type: application/json" `
      -d $body
    
    Start-Sleep -Seconds 1
}

# Verify entries in Redis
redis-cli
> SCAN 0 MATCH "dejavu_cache_v1:*" COUNT 100
# Should see 3 cache entries
```

**Step 2: Invalidate a single entry**

```powershell
# Get a cache key from the SCAN output above (e.g., <cache_key>)
$cache_key = "<cache_key>"

# Invalidate it
curl -X DELETE http://localhost:8000/admin/cache/entry/$cache_key

# Verify it's gone
redis-cli
> EXISTS "dejavu_cache_v1:$cache_key"
# Should return 0
```

**Step 3: Attempt to invalidate a nonexistent entry**

```powershell
# Try to delete an entry that doesn't exist
curl -X DELETE http://localhost:8000/admin/cache/entry/nonexistent-key

# Expected response: { "deleted": false, "cache_key": "nonexistent-key" }
```

**Step 4: Clear the entire cache**

```powershell
# Clear all entries
curl -X DELETE http://localhost:8000/admin/cache

# Example response: { "deleted_count": 2, "status": "cache_cleared" }

# Verify cache is empty
redis-cli
> SCAN 0 MATCH "dejavu_cache_v1:*" COUNT 100
# Should return no keys (or very few)
```

**Expected Results:**
- ✓ `DELETE /admin/cache/entry/{cache_key}` with existing key → `deleted=true`
- ✓ `DELETE /admin/cache/entry/{cache_key}` with missing key → `deleted=false` (no error)
- ✓ `DELETE /admin/cache` → returns count of deleted entries
- ✓ Entries removed from Redis after deletion

---

## FR3.3 — Threshold Tuning

### Overview
Admin can read and update the similarity threshold at runtime without restarting.

### Test Steps

**Step 1: Read the current threshold**

```powershell
curl -X GET http://localhost:8000/admin/threshold

# Expected: { "threshold": 0.95 }
```

**Step 2: Update the threshold to a lower value**

```powershell
curl -X PUT http://localhost:8000/admin/threshold `
  -H "Content-Type: application/json" `
  -d '{"threshold": 0.80}'

# Expected: { "previous": 0.95, "current": 0.80 }
```

**Step 3: Verify the updated threshold is returned**

```powershell
curl -X GET http://localhost:8000/admin/threshold

# Expected: { "threshold": 0.80 }
```

**Step 4: Test boundary conditions**

```powershell
# Set to 0.0 (minimum)
curl -X PUT http://localhost:8000/admin/threshold `
  -H "Content-Type: application/json" `
  -d '{"threshold": 0.0}'
# Expected: { "previous": 0.80, "current": 0.0 }

# Set to 1.0 (maximum)
curl -X PUT http://localhost:8000/admin/threshold `
  -H "Content-Type: application/json" `
  -d '{"threshold": 1.0}'
# Expected: { "previous": 0.0, "current": 1.0 }

# Try invalid (above 1.0) — should get 422
curl -X PUT http://localhost:8000/admin/threshold `
  -H "Content-Type: application/json" `
  -d '{"threshold": 1.01}'
# Expected: HTTP 422

# Try invalid (below 0.0) — should get 422
curl -X PUT http://localhost:8000/admin/threshold `
  -H "Content-Type: application/json" `
  -d '{"threshold": -0.01}'
# Expected: HTTP 422
```

**Step 5: Verify threshold persists to Redis**

```powershell
# Set threshold to 0.75
curl -X PUT http://localhost:8000/admin/threshold `
  -H "Content-Type: application/json" `
  -d '{"threshold": 0.75}'

# Check Redis for persistence
redis-cli
> GET "dejavu:threshold"
# Should return "0.75" (if persistence is enabled)
```

**Expected Results:**
- ✓ `GET /admin/threshold` returns current threshold
- ✓ `PUT /admin/threshold` updates the value immediately
- ✓ Updated value is visible on subsequent `GET` requests
- ✓ Invalid values (< 0.0 or > 1.0) rejected with 422
- ✓ Threshold persisted to Redis

---

## FR3.4 — Rule-Based Adaptive Thresholds

### Overview
The effective threshold is dynamically adjusted based on prompt characteristics:
- Short prompts (< 6 tokens) → lower by 0.02
- Long prompts (≥ 80 tokens) → raise by 0.02
- Question prompts (ends with '?') → lower by 0.01
- Code prompts (contains \`\`\` or code tokens) → raise by 0.03
- Volatile prompts (temporal/current info) → lower by 0.03

### Test Steps

**Step 1: Set base threshold to 0.90 for clarity**

```powershell
curl -X PUT http://localhost:8000/admin/threshold `
  -H "Content-Type: application/json" `
  -d '{"threshold": 0.90}'
```

**Step 2: Test short prompt (should be easier to hit cache)**

```powershell
# Store a short prompt
$body = @{
    model = "llama3-8b-8192"
    messages = @(
        @{ role = "user"; content = "Hi" }
    )
} | ConvertTo-Json

curl -X POST http://localhost:8000/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d $body

# Try to match with a similar short prompt
# The effective threshold should be lowered (0.90 - 0.02 = 0.88)
# so even looser matches will hit the cache
$body = @{
    model = "llama3-8b-8192"
    messages = @(
        @{ role = "user"; content = "Hello" }
    )
} | ConvertTo-Json

curl -X POST http://localhost:8000/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d $body

# Check X-Cache header — should be HIT if adaptive threshold worked
# (Note: This depends on embedding similarity; may still be MISS)
```

**Step 3: Test long prompt (should require tighter match)**

```powershell
# Create a very long prompt (80+ tokens)
$longPrompt = "Explain in detail with examples how " + 
              [string]::Join(" ", @("the") * 90) + 
              " concept works in computer science"

$body = @{
    model = "llama3-8b-8192"
    messages = @(
        @{ role = "user"; content = $longPrompt }
    )
} | ConvertTo-Json

curl -X POST http://localhost:8000/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d $body

# The effective threshold should be raised (0.90 + 0.02 = 0.92)
# so only very similar long prompts will hit the cache
```

**Step 4: Test question prompt**

```powershell
# Store a question
$body = @{
    model = "llama3-8b-8192"
    messages = @(
        @{ role = "user"; content = "What is the capital of France?" }
    )
} | ConvertTo-Json

curl -X POST http://localhost:8000/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d $body

# Effective threshold: 0.90 - 0.01 = 0.89 (questions are rephrased more freely)
```

**Step 5: Test volatile prompt**

```powershell
# Store a volatile prompt
$body = @{
    model = "llama3-8b-8192"
    messages = @(
        @{ role = "user"; content = "What is the current Bitcoin price today?" }
    )
} | ConvertTo-Json

curl -X POST http://localhost:8000/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d $body

# Effective threshold: 0.90 - 0.03 = 0.87 (volatile prompts lower the bar)

# Try to match with a rephrased volatile prompt
$body = @{
    model = "llama3-8b-8192"
    messages = @(
        @{ role = "user"; content = "Tell me today's BTC rate please." }
    )
} | ConvertTo-Json

curl -X POST http://localhost:8000/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d $body

# Should be more likely to cache-hit due to lowered threshold
```

**Step 6: Test code prompt**

```powershell
# Store a code prompt
$body = @{
    model = "llama3-8b-8192"
    messages = @(
        @{ role = "user"; content = "What does this code do?`n\`\`\`python`nfor i in range(10): print(i)`n\`\`\`" }
    )
} | ConvertTo-Json

curl -X POST http://localhost:8000/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d $body

# Effective threshold: 0.90 + 0.03 = 0.93 (code requires tighter match)
```

**Expected Results:**
- ✓ Short prompts use lowered effective threshold (easier cache hits)
- ✓ Long prompts use raised effective threshold (tighter matching required)
- ✓ Questions use slightly lowered effective threshold
- ✓ Volatile prompts use significantly lowered effective threshold
- ✓ Code prompts use raised effective threshold
- ✓ All effective thresholds stay within [0.0, 1.0]

---

## FR3.5 — In-Flight Redis Locking

### Overview
When multiple identical requests arrive concurrently, a distributed Redis lock ensures only ONE Groq call is made. The first request acquires the lock, calls Groq, stores the result, and releases the lock. Other requests wait for the lock, then perform a second lookup and return the cached result.

### Test Steps

**Step 1: Clear the cache**

```powershell
curl -X DELETE http://localhost:8000/admin/cache
```

**Step 2: Send 5 concurrent identical requests**

Open PowerShell and run this script (`concurrent_test.ps1`):

```powershell
# concurrent_test.ps1
$url = "http://localhost:8000/v1/chat/completions"
$headers = @{ "Content-Type" = "application/json" }
$prompt = "What is the capital of France?"
$body = @{
    model = "llama3-8b-8192"
    messages = @(
        @{ role = "user"; content = $prompt }
    )
} | ConvertTo-Json

$jobs = @()
for ($i = 1; $i -le 5; $i++) {
    $job = Start-Job -ScriptBlock {
        param($url, $headers, $body)
        Invoke-WebRequest -Uri $url -Method Post -Headers $headers -Body $body -UseBasicParsing
    } -ArgumentList $url, $headers, $body
    $jobs += $job
}

# Wait for all jobs
$results = $jobs | Wait-Job | Receive-Job

# Count how many got X-Cache: HIT vs MISS
$hits = 0
$misses = 0
foreach ($result in $results) {
    if ($result.Headers["X-Cache"] -eq "HIT") { $hits++ }
    else { $misses++ }
}

Write-Host "Results: $misses MISS, $hits HIT"
# Expected: 1 MISS (first request), 4 HIT (other requests returning from cache)
```

Run it:
```powershell
./concurrent_test.ps1
```

**Step 3: Verify only ONE Groq API call was made**

Check the Groq API dashboard or enable request logging:

```powershell
# Enable debug logging in your backend to see Groq calls
# Look for "Cache MISS" logs — should see exactly 1

# Or use curl with timing to observe latency differences:
$url = "http://localhost:8000/v1/chat/completions"
$headers = @{ "Content-Type" = "application/json" }
$prompt = "Explain photosynthesis."
$body = @{
    model = "llama3-8b-8192"
    messages = @(
        @{ role = "user"; content = $prompt }
    )
} | ConvertTo-Json

# First request (MISS — slow, calls Groq)
$time1 = Measure-Command { 
    Invoke-WebRequest -Uri $url -Method Post -Headers $headers -Body $body -UseBasicParsing
}
Write-Host "First request (MISS): $($time1.TotalMilliseconds)ms"

# Second request (HIT — fast, returns from cache)
$time2 = Measure-Command { 
    Invoke-WebRequest -Uri $url -Method Post -Headers $headers -Body $body -UseBasicParsing
}
Write-Host "Second request (HIT): $($time2.TotalMilliseconds)ms"

# Expected: First >> Second (first is much slower due to Groq call)
```

**Step 4: Test lock timeout fallback**

```powershell
# Clear cache
curl -X DELETE http://localhost:8000/admin/cache

# Send a request that should take a while to store
# (Artificially slow Redis or mock timeout)
# Even if the lock times out, the request should still succeed
$body = @{
    model = "llama3-8b-8192"
    messages = @(
        @{ role = "user"; content = "This should complete even with lock timeout" }
    )
} | ConvertTo-Json

curl -X POST http://localhost:8000/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d $body

# Expected: HTTP 200 response (no 503 or timeout)
```

**Step 5: Verify lock is released after success**

```powershell
# After a successful request, the lock key should not exist
redis-cli
> SCAN 0 MATCH "dejavu:lock:*" COUNT 100
# Should return no results (lock is released)

# If you want to be thorough, inspect the lock behavior:
# The lock key has format "dejavu:lock:{cache_key}"
# It should have a TTL of 10 seconds (or be absent after request completes)
```

**Step 6: Test lock is released on error**

```powershell
# Make a request that will fail (bad model or API error)
$body = @{
    model = "nonexistent-model"
    messages = @(
        @{ role = "user"; content = "This will error" }
    )
} | ConvertTo-Json

curl -X POST http://localhost:8000/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d $body

# Even though it failed, the lock should be released
redis-cli
> SCAN 0 MATCH "dejavu:lock:*" COUNT 100
# Should return no results
```

**Expected Results:**
- ✓ First concurrent request → `X-Cache: MISS` (slow, calls Groq)
- ✓ Other concurrent requests → `X-Cache: HIT` (fast, returns from cache)
- ✓ Exactly ONE Groq API call per batch of identical concurrent requests
- ✓ Lock times out gracefully without crashing (fallback to direct provider call)
- ✓ Lock is released after successful request
- ✓ Lock is released after error response
- ✓ No deadlocks observed

---

## Integration Test: Full Stage 3 Flow

Combine all five requirements in one workflow:

```powershell
# 1. Clear cache
curl -X DELETE http://localhost:8000/admin/cache

# 2. Set threshold to 0.95 (FR3.3)
curl -X PUT http://localhost:8000/admin/threshold `
  -H "Content-Type: application/json" `
  -d '{"threshold": 0.95}'

# 3. Make a request with a volatile prompt (FR3.1 — short TTL)
$body = @{
    model = "llama3-8b-8192"
    messages = @(
        @{ role = "user"; content = "What is Bitcoin worth today?" }
    )
} | ConvertTo-Json

curl -X POST http://localhost:8000/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d $body

# 4. Lower threshold (FR3.3)
curl -X PUT http://localhost:8000/admin/threshold `
  -H "Content-Type: application/json" `
  -d '{"threshold": 0.80}'

# 5. Make a similar request (should hit cache due to lower threshold)
$body = @{
    model = "llama3-8b-8192"
    messages = @(
        @{ role = "user"; content = "Tell me BTC price currently." }
    )
} | ConvertTo-Json

$resp = curl -X POST http://localhost:8000/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d $body

# Check X-Cache header
echo $resp | Select-String "X-Cache"

# 6. Send 10 concurrent identical requests (FR3.5 — should be 1 MISS, 9 HIT)
# Use the concurrent_test.ps1 script from Step 2 above

# 7. Invalidate the cache entry (FR3.2)
# Get cache key and run:
curl -X DELETE http://localhost:8000/admin/cache/entry/<cache_key>

# 8. Verify cache is invalidated
$body = @{
    model = "llama3-8b-8192"
    messages = @(
        @{ role = "user"; content = "Tell me BTC price currently." }
    )
} | ConvertTo-Json

$resp = curl -X POST http://localhost:8000/v1/chat/completions `
  -H "Content-Type: application/json" `
  -d $body

# Should be MISS (cache was cleared)
```

---

## Troubleshooting

| Issue | Diagnosis | Fix |
|---|---|---|
| All requests return 503 | Cache service unavailable | Verify Redis is running: `redis-cli ping` should return `PONG` |
| Concurrent requests don't return cache hits | Locking not working or taking too long | Check Redis for `dejavu:lock:*` keys; ensure TTL is not too short |
| Threshold updates don't affect lookups | Policy not initialized | Verify `_startup()` event ran; check logs for "ThresholdPolicy ready" |
| TTL classifier not working | Hardcoded TTL somewhere | Verify `cache_service.store()` calls `_classify_ttl()` |
| Admin endpoints return 404 | Routes not mounted | Verify `admin.py` router is included in `main.py` |

---

## Success Criteria

All Stage 3 requirements are **PASS** when:

1. **FR3.1**: Stable prompts cached with 86400s TTL; volatile prompts with 3600s TTL
2. **FR3.2**: Endpoints `/admin/cache/entry/{key}` and `/admin/cache` work; nonexistent keys handled gracefully
3. **FR3.3**: `GET/PUT /admin/threshold` work; values persisted to Redis; boundaries validated
4. **FR3.4**: Adaptive threshold rules observed (short/long/question/code/volatile adjustments)
5. **FR3.5**: Concurrent identical misses produce exactly 1 Groq call; lock released on success/error

---

## Next Steps

After manual verification:

1. Review logs for any errors or warnings
2. Verify no Stage 1/2 endpoints were broken
3. Check Prometheus metrics at `http://localhost:8000/metrics` for cache hit/miss counts
4. Archive test results for documentation

---

