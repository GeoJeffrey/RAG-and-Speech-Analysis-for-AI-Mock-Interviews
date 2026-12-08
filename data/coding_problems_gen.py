# Regenerate: python data/coding_problems_gen.py data/coding_problems
"""Writes data/coding_problems/*.yaml. Expected outputs come from the reference
solutions, run here, so no expected value is typed by hand."""
import sys
import textwrap
from pathlib import Path

import yaml

OUT = Path(sys.argv[1])
OUT.mkdir(parents=True, exist_ok=True)


class Lit(str):
    pass


yaml.add_representer(Lit, lambda d, s: d.represent_scalar("tag:yaml.org,2002:str", s, style="|"))

P = []


class NoAlias(yaml.SafeDumper):
    def ignore_aliases(self, data):
        return True


NoAlias.add_representer(Lit, lambda d, s: d.represent_scalar("tag:yaml.org,2002:str", s, style="|"))


def problem(pid, title, difficulty, topic, py_name, js_name, params, statement, reference, examples, tests,
            minutes, compare="exact"):
    ns = {}
    exec(textwrap.dedent(reference), ns)
    fn = ns[py_name]

    def case(args, note=None):
        import copy
        c = {"args": args, "expected": fn(*copy.deepcopy(args))}
        if note:
            c["explanation"] = note
        return c

    py_sig = f"def {py_name}({', '.join(params)}):\n    # Write your solution here\n    pass\n"
    js_params = ", ".join("".join(w.capitalize() if i else w for i, w in enumerate(p.split("_"))) for p in params)
    js_sig = f"function {js_name}({js_params}) {{\n  // Write your solution here\n}}\n"
    P.append({
        "id": pid, "title": title, "difficulty": difficulty, "topic": topic, "minutes": minutes,
        "function": {"python": py_name, "javascript": js_name},
        "statement": Lit(textwrap.dedent(statement).strip() + "\n"),
        "starter": {"python": Lit(py_sig), "javascript": Lit(js_sig)},
        "compare": compare,
        "examples": [case(*e) if isinstance(e, tuple) else case(e) for e in examples],
        "tests": [case(t) for t in tests],
        "reference_python": Lit(textwrap.dedent(reference).strip() + "\n"),
    })


# ── easy ─────────────────────────────────────────────────────────────────────
problem("two-sum", "Two Sum", "easy", "hash map", "two_sum", "twoSum", ["nums", "target"], """
    Given a list of integers `nums` and an integer `target`, return the indices `[i, j]` (with `i < j`)
    of the two numbers that add up to `target`. Exactly one answer exists. Aim for better than O(n²).
    """, """
    def two_sum(nums, target):
        seen = {}
        for j, x in enumerate(nums):
            if target - x in seen:
                return [seen[target - x], j]
            seen[x] = j
    """, [([[2, 7, 11, 15], 9], "2 + 7 = 9"), ([[3, 2, 4], 6], "2 + 4 = 6")],
    [[[3, 3], 6], [[1, 5, 9, 13], 22], [[-4, 8, 2, 10], 6], [[0, 4, 3, 0], 0], [[5, 75, 25], 100],
     [list(range(1, 2001)), 3999], [[1, -1], 0]], 15)

problem("valid-parentheses", "Valid Brackets", "easy", "stack", "is_valid", "isValid", ["s"], """
    Given a string `s` of the characters `()[]{}`, return `true` if every bracket is closed by the same
    type of bracket in the right order, otherwise `false`. The empty string is valid.
    """, """
    def is_valid(s):
        pairs = {")": "(", "]": "[", "}": "{"}
        stack = []
        for ch in s:
            if ch in pairs:
                if not stack or stack.pop() != pairs[ch]:
                    return False
            else:
                stack.append(ch)
        return not stack
    """, [(["()[]{}"], "each pair closes in order"), (["(]"], "a ( is closed by ]")],
    [[""], ["([{}])"], ["(("], ["))"], ["([)]"], ["{[]}()"], ["(" * 500 + ")" * 500], ["]"]], 15)

problem("reverse-words", "Reverse Words", "easy", "strings", "reverse_words", "reverseWords", ["s"], """
    Given a sentence `s`, return the words in reverse order, separated by single spaces.
    `s` may have leading, trailing or repeated spaces; the result has none.
    """, """
    def reverse_words(s):
        return " ".join(reversed(s.split()))
    """, [(["the sky is blue"], None), (["  hello   world  "], "extra spaces are dropped")],
    [["a"], ["   "], ["one two"], ["  x  y  z "], ["keep CASE as Is"], [" ".join(str(i) for i in range(300))]], 15)

problem("binary-search", "Binary Search", "easy", "binary search", "search", "search", ["nums", "target"], """
    Given a sorted list of distinct integers `nums` and a `target`, return the index of `target`,
    or -1 if it is not there. Your solution must run in O(log n).
    """, """
    def search(nums, target):
        lo, hi = 0, len(nums) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            if nums[mid] == target:
                return mid
            if nums[mid] < target:
                lo = mid + 1
            else:
                hi = mid - 1
        return -1
    """, [([[-1, 0, 3, 5, 9, 12], 9], None), ([[-1, 0, 3, 5, 9, 12], 2], "2 is missing")],
    [[[], 1], [[5], 5], [[5], 4], [[1, 3], 3], [list(range(0, 20000, 2)), 7778], [list(range(0, 20000, 2)), 7777],
     [[-10, -5, 0], -10]], 15)

problem("max-profit", "Best Day to Sell", "easy", "arrays", "max_profit", "maxProfit", ["prices"], """
    `prices[i]` is a share price on day `i`. Buy on one day and sell on a later day.
    Return the largest profit you can make, or 0 if no trade makes money.
    """, """
    def max_profit(prices):
        best, low = 0, float("inf")
        for p in prices:
            low = min(low, p)
            best = max(best, p - low)
        return best
    """, [([[7, 1, 5, 3, 6, 4]], "buy at 1, sell at 6"), ([[7, 6, 4, 3, 1]], "prices only fall")],
    [[[]], [[5]], [[1, 2]], [[2, 4, 1, 7]], [[3, 3, 3]], [list(range(10000, 0, -1))], [[2, 1, 2, 1, 0, 1, 2]]], 15)

# ── medium ───────────────────────────────────────────────────────────────────
problem("longest-unique-substring", "Longest Substring Without Repeats", "medium", "strings",
        "length_of_longest", "lengthOfLongest", ["s"], """
    Given a string `s`, return the length of the longest substring (contiguous) with no repeated characters.
    """, """
    def length_of_longest(s):
        last, start, best = {}, 0, 0
        for i, ch in enumerate(s):
            if ch in last and last[ch] >= start:
                start = last[ch] + 1
            last[ch] = i
            best = max(best, i - start + 1)
        return best
    """, [(["abcabcbb"], '"abc"'), (["bbbbb"], '"b"')],
    [[""], ["pwwkew"], [" "], ["dvdf"], ["abba"], ["abcdefghijklmnopqrstuvwxyz" * 40], ["tmmzuxt"]], 25)

problem("container-most-water", "Container With Most Water", "medium", "two pointers", "max_area", "maxArea",
        ["heights"], """
    `heights[i]` is the height of a vertical line at position `i`. Two lines and the x-axis form a container.
    Return the most water a container can hold: `min(heights[i], heights[j]) * (j - i)`. Aim for O(n).
    """, """
    def max_area(heights):
        i, j, best = 0, len(heights) - 1, 0
        while i < j:
            best = max(best, min(heights[i], heights[j]) * (j - i))
            if heights[i] < heights[j]:
                i += 1
            else:
                j -= 1
        return best
    """, [([[1, 8, 6, 2, 5, 4, 8, 3, 7]], "lines 1 and 8: 7 * 7 = 49"), ([[1, 1]], None)],
    [[[4, 3, 2, 1, 4]], [[1, 2, 1]], [[2, 3, 10, 5, 7, 8, 9]], [[1, 2, 4, 3]], [list(range(1, 3001))], [[0, 0]]], 25)

problem("daily-temperatures", "Days Until Warmer", "medium", "stack", "days_until_warmer", "daysUntilWarmer",
        ["temps"], """
    Given daily temperatures `temps`, return a list where item `i` is how many days you wait after day `i`
    for a warmer day, or 0 if none comes. Aim for O(n).
    """, """
    def days_until_warmer(temps):
        out = [0] * len(temps)
        stack = []
        for i, t in enumerate(temps):
            while stack and temps[stack[-1]] < t:
                j = stack.pop()
                out[j] = i - j
            stack.append(i)
        return out
    """, [([[73, 74, 75, 71, 69, 72, 76, 73]], None), ([[30, 40, 50, 60]], None)],
    [[[30, 60, 90]], [[90, 80, 70]], [[]], [[50, 50, 51]], [list(range(5000, 0, -1)) + [9999]], [[1]]], 25)

problem("search-rotated", "Search a Rotated List", "medium", "binary search", "search_rotated", "searchRotated",
        ["nums", "target"], """
    A sorted list of distinct integers was rotated at an unknown point (for example `[4,5,6,7,0,1,2]`).
    Return the index of `target`, or -1. Your solution must run in O(log n).
    """, """
    def search_rotated(nums, target):
        lo, hi = 0, len(nums) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            if nums[mid] == target:
                return mid
            if nums[lo] <= nums[mid]:
                if nums[lo] <= target < nums[mid]:
                    hi = mid - 1
                else:
                    lo = mid + 1
            else:
                if nums[mid] < target <= nums[hi]:
                    lo = mid + 1
                else:
                    hi = mid - 1
        return -1
    """, [([[4, 5, 6, 7, 0, 1, 2], 0], None), ([[4, 5, 6, 7, 0, 1, 2], 3], "3 is missing")],
    [[[1], 0], [[1], 1], [[3, 1], 1], [[5, 1, 3], 5], [list(range(500, 1000)) + list(range(500)), 250],
     [[6, 7, 1, 2, 3, 4, 5], 7], [[1, 2, 3, 4], 5]], 25)

problem("coin-change", "Fewest Coins", "medium", "dynamic programming", "coin_change", "coinChange",
        ["coins", "amount"], """
    Given coin values `coins` (unlimited of each) and an `amount`, return the fewest coins that make
    exactly `amount`, or -1 if it cannot be made.
    """, """
    def coin_change(coins, amount):
        INF = amount + 1
        best = [0] + [INF] * amount
        for a in range(1, amount + 1):
            for c in coins:
                if c <= a and best[a - c] + 1 < best[a]:
                    best[a] = best[a - c] + 1
        return best[amount] if best[amount] <= amount else -1
    """, [([[1, 2, 5], 11], "5 + 5 + 1"), ([[2], 3], "3 cannot be made from 2s")],
    [[[1], 0], [[1], 2], [[186, 419, 83, 408], 6249], [[2, 5, 10, 1], 27], [[3, 7], 5], [[1, 3, 4], 6]], 25)

problem("tree-depth", "Depth of a Tree", "medium", "trees", "max_depth", "maxDepth", ["tree"], """
    A binary tree is given in level order as a list, with `null` (`None` in Python) for a missing child,
    as on LeetCode: `[3, 9, 20, null, null, 15, 7]` is a root 3 with children 9 and 20, and 20 has
    children 15 and 7. Return the number of nodes on the longest path from the root down to a leaf.
    """, """
    def max_depth(tree):
        if not tree or tree[0] is None:
            return 0
        depth, level, i = 0, 1, 1   # nodes on the current level, next list index
        while level:
            depth += 1
            nxt = 0
            for _ in range(level):
                for _ in range(2):
                    if i < len(tree) and tree[i] is not None:
                        nxt += 1
                    i += 1
            level = nxt
        return depth
    """, [([[3, 9, 20, None, None, 15, 7]], None), ([[1, None, 2]], None)],
    [[[]], [[1]], [[1, 2, 3, 4, 5, 6, 7]], [[1, 2, None, 3, None, 4, None, 5]],
     [[1, None, 2, None, 3, None, 4]], [[0, 1, 2, None, None, 3]]], 25)

problem("count-islands", "Count the Islands", "medium", "graphs", "num_islands", "numIslands", ["grid"], """
    `grid` is a list of strings of `1` (land) and `0` (water). An island is land connected up, down,
    left or right. Return the number of islands.
    """, """
    def num_islands(grid):
        rows, cols = len(grid), len(grid[0]) if grid else 0
        seen = set()
        count = 0
        for r in range(rows):
            for c in range(cols):
                if grid[r][c] == "1" and (r, c) not in seen:
                    count += 1
                    stack = [(r, c)]
                    seen.add((r, c))
                    while stack:
                        y, x = stack.pop()
                        for dy, dx in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                            ny, nx = y + dy, x + dx
                            if 0 <= ny < rows and 0 <= nx < cols and grid[ny][nx] == "1" and (ny, nx) not in seen:
                                seen.add((ny, nx))
                                stack.append((ny, nx))
        return count
    """, [([["11000", "11000", "00100", "00011"]], None), ([["111", "010", "111"]], "all one island")],
    [[[]], [["0"]], [["1"]], [["101", "010", "101"]], [["1" * 120] * 120], [["10" * 40] * 2],
     [["1110", "0010", "1010", "1110"]]], 25)

# ── hard ─────────────────────────────────────────────────────────────────────
problem("trapping-rain-water", "Trapped Rain Water", "hard", "two pointers", "trap", "trap", ["heights"], """
    `heights` is an elevation map where each bar has width 1. Return how much rain water it traps.
    Aim for O(n) time and O(1) extra space.
    """, """
    def trap(heights):
        i, j = 0, len(heights) - 1
        left = right = water = 0
        while i < j:
            if heights[i] < heights[j]:
                left = max(left, heights[i])
                water += left - heights[i]
                i += 1
            else:
                right = max(right, heights[j])
                water += right - heights[j]
                j -= 1
        return water
    """, [([[0, 1, 0, 2, 1, 0, 1, 3, 2, 1, 2, 1]], None), ([[4, 2, 0, 3, 2, 5]], None)],
    [[[]], [[3]], [[1, 2, 3]], [[3, 0, 3]], [[5, 4, 1, 2]], [[0, 5] * 2000 + [0]], [[2, 0, 2, 0, 2]]], 40)

problem("edit-distance", "Edit Distance", "hard", "dynamic programming", "min_distance", "minDistance",
        ["word1", "word2"], """
    Return the fewest single-character edits (insert, delete or replace) that turn `word1` into `word2`.
    """, """
    def min_distance(word1, word2):
        prev = list(range(len(word2) + 1))
        for i, a in enumerate(word1, 1):
            cur = [i] + [0] * len(word2)
            for j, b in enumerate(word2, 1):
                cur[j] = prev[j - 1] if a == b else 1 + min(prev[j - 1], prev[j], cur[j - 1])
            prev = cur
        return prev[-1]
    """, [(["horse", "ros"], "horse -> rorse -> rose -> ros"), (["intention", "execution"], None)],
    [["", ""], ["", "abc"], ["abc", ""], ["same", "same"], ["kitten", "sitting"], ["a" * 300, "b" * 300],
     ["sunday", "saturday"]], 40)

problem("word-ladder", "Word Ladder", "hard", "graphs", "ladder_length", "ladderLength",
        ["begin", "end", "words"], """
    Change `begin` into `end` one letter at a time; every word along the way must be in `words`.
    Return the number of words in the shortest such sequence (including `begin` and `end`), or 0 if
    there is none. `begin` need not be in `words`; `end` must be.
    """, """
    from collections import deque

    def ladder_length(begin, end, words):
        words = set(words)
        if end not in words:
            return 0
        queue, seen = deque([(begin, 1)]), {begin}
        while queue:
            word, steps = queue.popleft()
            if word == end:
                return steps
            for i in range(len(word)):
                for ch in "abcdefghijklmnopqrstuvwxyz":
                    nxt = word[:i] + ch + word[i + 1:]
                    if nxt in words and nxt not in seen:
                        seen.add(nxt)
                        queue.append((nxt, steps + 1))
        return 0
    """, [(["hit", "cog", ["hot", "dot", "dog", "lot", "log", "cog"]], "hit hot dot dog cog"),
          (["hit", "cog", ["hot", "dot", "dog", "lot", "log"]], "cog is not in the list")],
    [["a", "c", ["a", "b", "c"]], ["hot", "dog", ["hot", "dog"]], ["red", "tax", ["ted", "tex", "red", "tax", "tad", "den", "rex", "pee"]],
     ["same", "same", ["same"]], ["cold", "warm", ["cord", "card", "ward", "wark", "warm", "corm", "worm", "word", "wore"]],
     ["aaa", "bbb", ["aab", "abb", "bbb", "baa"]]], 40)

assert len(P) == 15
for p in P:
    assert len(p["examples"]) == 2 and len(p["tests"]) >= 6, p["id"]
    (OUT / f"{p['id']}.yaml").write_text(yaml.dump(p, Dumper=NoAlias, sort_keys=False, allow_unicode=True, width=110, default_flow_style=None), encoding="utf-8")
print({d: sum(p["difficulty"] == d for p in P) for d in ("easy", "medium", "hard")})
