// splitmate-backend/controllers/settlement.js
//
// Graph-based debt simplification for a trip.
//
//   V = trip members (vertices)
//   E = debt edges "debtor owes creditor X paise", one or more per expense
//
// Pipeline:
//   1. buildDebtGraph   expenses -> edge list                      O(total payer + split entries)
//   2. simplifyDebts    net every vertex, then two-pointer settle   O(V + E)
//   3. minTransfersExact optional exact minimum (bitmask DP)        O(k * 2^k), k = non-zero people
//
// All money is handled as integer paise, so balances always sum to exactly zero
// and no epsilon comparisons are needed.

const MAX_EXACT_PEOPLE = 16; // 2^16 * 16 ~ 1M steps; beyond this the exact solver is skipped

function toPaise(amount) {
  const n = Number(amount);
  return Number.isFinite(n) ? Math.round(n * 100) : 0;
}

function idOf(ref) {
  if (ref === null || ref === undefined) return '';
  return String(ref._id || ref);
}

// Split `total` paise across `weights` so the parts are integers that add up to
// exactly `total` (largest-remainder method). Weights may be fractional.
function distribute(total, weights) {
  const weightSum = weights.reduce((s, w) => s + w, 0);
  if (weights.length === 0 || weightSum <= 0) return weights.map(() => 0);

  const raw = weights.map(w => (total * w) / weightSum);
  const parts = raw.map(Math.floor);
  let remainder = total - parts.reduce((s, p) => s + p, 0);

  const order = raw
    .map((r, i) => ({ i, frac: r - Math.floor(r) }))
    .sort((a, b) => b.frac - a.frac || a.i - b.i);
  for (let k = 0; remainder > 0; k = (k + 1) % order.length, remainder--) {
    parts[order[k].i] += 1;
  }
  return parts;
}

// Settle a list of integer balances (positive = owes money, negative = is owed)
// with two pointers. Every step zeroes at least one person, so it emits at most
// (non-zero people - 1) transfers and runs in O(V).
function twoPointerSettle(balances) {
  const debtors = [];
  const creditors = [];
  for (const [index, balance] of balances) {
    if (balance > 0) debtors.push([index, balance]);
    else if (balance < 0) creditors.push([index, -balance]);
  }

  const transfers = [];
  let i = 0;
  let j = 0;
  while (i < debtors.length && j < creditors.length) {
    const pay = Math.min(debtors[i][1], creditors[j][1]);
    transfers.push({ from: debtors[i][0], to: creditors[j][0], amountPaise: pay });
    debtors[i][1] -= pay;
    creditors[j][1] -= pay;
    if (debtors[i][1] === 0) i++;
    if (creditors[j][1] === 0) j++;
  }
  return transfers;
}

// Turn one expense into exact debt edges. Members who paid more than their share
// are creditors, the rest are debtors; within the expense the debtors are matched
// to the creditors, so a single-payer expense gives one edge per participant.
function expenseToEdges(expense, indexOf) {
  const total = toPaise(expense.amount);
  if (total <= 0) return [];

  const payers = (expense.paidBy || [])
    .map(p => ({ idx: indexOf.get(idOf(p.user)), w: Number(p.amount) || 0 }))
    .filter(p => p.idx !== undefined && p.w > 0);

  let sharers;
  if (expense.splitType === 'exact' && Array.isArray(expense.splits) && expense.splits.length > 0) {
    sharers = expense.splits
      .map(s => ({ idx: indexOf.get(idOf(s.user)), w: Number(s.amount) || 0 }))
      .filter(s => s.idx !== undefined && s.w > 0);
  } else {
    sharers = (expense.splitBetween || [])
      .map(u => ({ idx: indexOf.get(idOf(u)), w: 1 }))
      .filter(s => s.idx !== undefined);
  }
  if (payers.length === 0 || sharers.length === 0) return [];

  const paid = distribute(total, payers.map(p => p.w));
  const owed = distribute(total, sharers.map(s => s.w));

  const net = new Map(); // member index -> paise this member owes for this expense
  sharers.forEach((s, k) => net.set(s.idx, (net.get(s.idx) || 0) + owed[k]));
  payers.forEach((p, k) => net.set(p.idx, (net.get(p.idx) || 0) - paid[k]));

  return twoPointerSettle(net.entries()).map(t => [t.from, t.to, t.amountPaise]);
}

// Build the trip's debt graph as an edge list: [debtorIndex, creditorIndex, paise].
function buildDebtGraph(members, expenses) {
  const indexOf = new Map();
  members.forEach((m, i) => indexOf.set(idOf(m), i));

  const edges = [];
  for (const expense of expenses || []) {
    for (const edge of expenseToEdges(expense, indexOf)) edges.push(edge);
  }
  return { n: members.length, edges };
}

// Net balance of every vertex: one pass over the edges, O(E) after O(V) setup.
function netBalances(n, edges) {
  const net = new Array(n).fill(0);
  for (const [debtor, creditor, amount] of edges) {
    net[debtor] += amount;
    net[creditor] -= amount;
  }
  return net;
}

// Greedy simplification on net balances: O(V + E), at most V - 1 transfers.
// Cycles (A->B->C->A) cancel out in the netting step, so no cycle detection is needed.
//   1. net every vertex                                   O(E)
//   2. hash-map pass: a debtor whose amount equals some
//      creditor's amount pays that creditor directly      O(V) expected
//      (each such pair is a zero-sum group of size 2 and saves one transfer)
//   3. two pointers over whoever is left                  O(V)
function simplifyDebts(n, edges) {
  const net = netBalances(n, edges);
  const transfers = [];

  const creditorsByAmount = new Map(); // amount owed -> creditor indices
  for (let i = 0; i < n; i++) {
    if (net[i] < 0) {
      const list = creditorsByAmount.get(-net[i]);
      if (list) list.push(i);
      else creditorsByAmount.set(-net[i], [i]);
    }
  }
  for (let i = 0; i < n; i++) {
    if (net[i] <= 0) continue;
    const list = creditorsByAmount.get(net[i]);
    if (list && list.length > 0) {
      const creditor = list.pop();
      transfers.push({ from: i, to: creditor, amountPaise: net[i] });
      net[creditor] = 0;
      net[i] = 0;
    }
  }

  return transfers.concat(twoPointerSettle(net.map((b, i) => [i, b])));
}

// How many debts the user would see without simplification: pairwise netting,
// i.e. the number of unordered pairs {a, b} whose debts do not cancel. This is
// exactly what the N x N balance matrix shows. O(E) with a hash map.
function countPairwiseDebts(edges) {
  const pairNet = new Map();
  for (const [debtor, creditor, amount] of edges) {
    const [lo, hi, sign] = debtor < creditor ? [debtor, creditor, 1] : [creditor, debtor, -1];
    const key = `${lo}:${hi}`;
    pairNet.set(key, (pairNet.get(key) || 0) + sign * amount);
  }
  let count = 0;
  for (const value of pairNet.values()) if (value !== 0) count++;
  return count;
}

// Exact minimum number of transfers. Minimum = k - (max number of disjoint
// zero-sum groups), which is NP-hard in general (it contains subset-sum), so this
// bitmask DP is only used for small groups: O(k * 2^k).
// Returns null when there are too many non-zero people.
function minTransfersExact(n, edges) {
  const net = netBalances(n, edges);
  const people = [];
  for (let i = 0; i < n; i++) if (net[i] !== 0) people.push(i);
  const k = people.length;
  if (k === 0) return [];
  if (k > MAX_EXACT_PEOPLE) return null;

  const size = 1 << k;
  const sum = new Array(size).fill(0);
  for (let mask = 1; mask < size; mask++) {
    const low = mask & -mask;
    const bit = 31 - Math.clz32(low);
    sum[mask] = sum[mask ^ low] + net[people[bit]];
  }

  // best[mask] = max number of zero-sum groups the members of `mask` can be cut into,
  // building the set one member at a time; `pick` remembers which member was added last.
  const best = new Int16Array(size);
  const pick = new Int8Array(size).fill(-1);
  for (let mask = 1; mask < size; mask++) {
    let top = -1;
    for (let b = 0; b < k; b++) {
      if (!(mask & (1 << b))) continue;
      const candidate = best[mask ^ (1 << b)];
      if (candidate > top) { top = candidate; pick[mask] = b; }
    }
    best[mask] = top + (sum[mask] === 0 ? 1 : 0);
  }

  // Replay the insertion order; every time the running set sums to zero a group closes.
  const order = [];
  for (let mask = size - 1; mask > 0; mask ^= 1 << pick[mask]) order.push(pick[mask]);
  order.reverse();

  const transfers = [];
  let group = [];
  let running = 0;
  for (const b of order) {
    group.push([people[b], net[people[b]]]);
    running |= 1 << b;
    if (sum[running] === 0) {
      transfers.push(...twoPointerSettle(group));
      group = [];
    }
  }
  return transfers;
}

// Full settlement report for one trip.
function buildSettlementPlan(members, expenses, { mode = 'greedy' } = {}) {
  const { n, edges } = buildDebtGraph(members, expenses);
  const net = netBalances(n, edges);
  const nonZeroPeople = net.filter(b => b !== 0).length;

  let transfers = simplifyDebts(n, edges);
  let algorithm = 'greedy-two-pointer';
  let complexity = 'O(V + E)';

  if (mode === 'optimal') {
    const exact = minTransfersExact(n, edges);
    if (exact) {
      transfers = exact;
      algorithm = 'exact-bitmask-dp';
      complexity = 'O(k * 2^k)';
    }
  }

  const pairwiseDebts = countPairwiseDebts(edges);
  const simplified = transfers.length;
  const reductionPercent = pairwiseDebts > 0
    ? Math.round(((pairwiseDebts - simplified) / pairwiseDebts) * 1000) / 10
    : 0;

  return {
    transfers,
    netBalancesPaise: net,
    stats: {
      people: n,
      peopleWithBalance: nonZeroPeople,
      debtEdges: edges.length,
      pairwiseDebts,
      simplifiedTransfers: simplified,
      reductionPercent,
      upperBound: Math.max(nonZeroPeople - 1, 0),
      algorithm,
      complexity
    }
  };
}

module.exports = {
  toPaise,
  distribute,
  twoPointerSettle,
  expenseToEdges,
  buildDebtGraph,
  netBalances,
  simplifyDebts,
  countPairwiseDebts,
  minTransfersExact,
  buildSettlementPlan,
  MAX_EXACT_PEOPLE
};
