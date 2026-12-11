"""Pure helpers for the circular schedule editor; durations are seconds."""

def compact_groups(blocks):
    keys = [(block["phase"], int(block["seconds"])) for block in blocks]
    groups = []
    index = 0
    while index < len(keys):
        best = (0, 1, 1)
        for size in range(1, (len(keys) - index) // 2 + 1):
            pattern = keys[index:index + size]
            count = 1
            while keys[index + size * count:index + size * (count + 1)] == pattern:
                count += 1
            gain = (count - 1) * size
            if gain > best[0]:
                best = (gain, size, count)
        _, size, count = best
        groups.append((index, blocks[index:index + size], count))
        index += size * count
    return groups

def fit_remaining(blocks, step, elapsed, target, rhythm, *, active_seconds=0):
    """Keep elapsed progress and fit the selected rhythm to the new end time."""
    step = min(max(0, step), len(blocks) - 1)
    elapsed = max(0, round(elapsed))
    target = max(1, int(round(target)))
    result = [dict(block) for block in blocks[:step]]
    current = dict(blocks[step])
    full_duration = max(current["seconds"], active_seconds, rhythm[step % len(rhythm)]["seconds"])
    remaining = min(target, max(1, full_duration - elapsed))
    current["seconds"] = elapsed + remaining
    result.append(current)
    budget = target - remaining
    # A former final block may have been cut short. Continue from the rhythm
    # itself so moving the end later cannot leave that fragment in the middle.
    while budget > 0:
        block = dict(rhythm[len(result) % len(rhythm)])
        block["seconds"] = min(block["seconds"], budget)
        result.append(block)
        budget -= block["seconds"]
    return result
