// Shared pure Quint helpers for tau and overlay models (#648).
//
// All definitions are pure and stateless so they can be imported by any
// behavioral model without introducing state variables.

module basic_spells {
  /// Return `s` with `x` inserted.
  pure def setAdd(s: Set[a], x: a): Set[a] =
    s.union(Set(x))

  /// Return `s` with `x` removed.
  pure def setRemove(s: Set[a], x: a): Set[a] =
    s.exclude(Set(x))

  /// Return true iff `s` has no elements.
  pure def setIsEmpty(s: Set[a]): bool =
    s.size() == 0

  /// Return true iff `s` has at least one element.
  pure def setNonEmpty(s: Set[a]): bool =
    s.size() > 0

  /// Guard helper that makes precondition intent explicit in actions.
  pure def require(cond: bool): bool =
    cond

  /// Return the greater of two integers.
  pure def maxInt(a: int, b: int): int =
    if (a >= b) a else b

  /// Return the lesser of two integers.
  pure def minInt(a: int, b: int): int =
    if (a <= b) a else b

  /// Look up `k` in map `m`, returning `defaultVal` when `k` is absent.
  pure def mapGetOr(m: a -> b, k: a, defaultVal: b): b =
    if (m.keys().contains(k)) m.get(k) else defaultVal

  /// Return true iff `x` appears at any index in list `xs`.
  pure def listContains(xs: List[a], x: a): bool =
    xs.indices().exists(i => xs[i] == x)

  run setHelpersTest = {
    val s0: Set[int] = Set()
    val s1 = setAdd(s0, 1)
    val s2 = setAdd(s1, 2)
    val s3 = setRemove(s2, 1)
    all {
      assert(setIsEmpty(s0)),
      assert(setNonEmpty(s1)),
      assert(s2 == Set(1, 2)),
      assert(s3 == Set(2)),
    }
  }

  run intAndRequireHelpersTest = all {
    assert(require(true)),
    assert(not(require(false))),
    assert(maxInt(3, 7) == 7),
    assert(maxInt(7, 3) == 7),
    assert(minInt(3, 7) == 3),
    assert(minInt(7, 3) == 3),
  }

  run mapAndListHelpersTest = {
    val m = Map("a" -> 1, "b" -> 2)
    all {
      assert(mapGetOr(m, "a", 0) == 1),
      assert(mapGetOr(m, "missing", 99) == 99),
      assert(listContains([10, 20, 30], 20)),
      assert(not(listContains([10, 20, 30], 40))),
    }
  }
}
