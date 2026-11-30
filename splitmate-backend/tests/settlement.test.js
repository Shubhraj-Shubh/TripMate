// Run with: npm test   (uses the built-in node:test runner, no extra packages)
const test = require('node:test');
const assert = require('node:assert/strict');
const {
  distribute,
  buildDebtGraph,
  netBalances,
  simplifyDebts,
  countPairwiseDebts,
  minTransfersExact,
  buildSettlementPlan
} = require('../controllers/settlement');

const people = names => names.map(name => ({ _id: name, name }));
const equal = (amount, payer, between) => ({
  amount,
  paidBy: [{ user: payer, amount }],
  splitBetween: between,
  splitType: 'equal'
});

// Applies the transfers to the net balances; everyone must end at exactly zero.
function assertSettlesEveryone(n, edges, transfers) {
  const net = netBalances(n, edges);
  for (const t of transfers) {
    assert.ok(t.amountPaise > 0, 'transfer amounts are positive');
    net[t.from] -= t.amountPaise;
    net[t.to] += t.amountPaise;
  }
  assert.deepEqual(net, new Array(n).fill(0));
}

// Plain exponential search used as a reference for the DP on small inputs.
function bruteForceMinTransfers(balances) {
  const list = balances.filter(b => b !== 0);
  const solve = i => {
    while (i < list.length && list[i] === 0) i++;
    if (i === list.length) return 0;
    let best = Infinity;
    for (let j = i + 1; j < list.length; j++) {
      if (list[i] * list[j] < 0) {
        list[j] += list[i];
        best = Math.min(best, 1 + solve(i + 1));
        list[j] -= list[i];
      }
    }
    return best;
  };
  return solve(0);
}

function randomTrip(rng, nPeople, nExpenses) {
  const members = people(Array.from({ length: nPeople }, (_, i) => `p${i}`));
  const expenses = [];
  for (let e = 0; e < nExpenses; e++) {
    const amount = Math.round(rng() * 500000) / 100 + 1;
    const between = members.filter(() => rng() < 0.7).map(m => m._id);
    if (between.length === 0) between.push(members[0]._id);
    if (rng() < 0.2) {
      // two payers splitting the bill
      const a = members[Math.floor(rng() * nPeople)]._id;
      const b = members[Math.floor(rng() * nPeople)]._id;
      const first = Math.round(amount * 40) / 100;
      expenses.push({
        amount,
        paidBy: [{ user: a, amount: first }, { user: b, amount: Math.round((amount - first) * 100) / 100 }],
        splitBetween: between,
        splitType: 'equal'
      });
    } else {
      expenses.push(equal(amount, members[Math.floor(rng() * nPeople)]._id, between));
    }
  }
  return { members, expenses };
}

function seededRng(seed) {
  let x = seed >>> 0;
  return () => {
    x = (x * 1664525 + 1013904223) >>> 0;
    return x / 2 ** 32;
  };
}

test('distribute keeps every paisa', () => {
  assert.deepEqual(distribute(100, [1, 1, 1]), [34, 33, 33]);
  assert.equal(distribute(99999, [3, 7, 11]).reduce((a, b) => a + b, 0), 99999);
});

test('worked example from the handbook settles in 2 transfers', () => {
  const members = people(['A', 'B', 'C', 'D']);
  const expenses = [
    equal(1200, 'A', ['A', 'B', 'C', 'D']),
    equal(800, 'B', ['A', 'B', 'C', 'D']),
    equal(400, 'C', ['C', 'D'])
  ];
  const plan = buildSettlementPlan(members, expenses);
  assert.deepEqual(plan.netBalancesPaise, [-70000, -30000, 30000, 70000]);
  const readable = plan.transfers.map(t => `${members[t.from].name}->${members[t.to].name}:${t.amountPaise / 100}`);
  assert.deepEqual(readable.sort(), ['C->B:300', 'D->A:700']);
  assert.equal(plan.stats.pairwiseDebts, 6);
  assert.equal(plan.stats.reductionPercent, 66.7);
});

test('a debt cycle cancels out completely', () => {
  const n = 3;
  const edges = [[0, 1, 10000], [1, 2, 10000], [2, 0, 10000]];
  assert.equal(countPairwiseDebts(edges), 3);
  assert.deepEqual(simplifyDebts(n, edges), []);
});

test('exact solver beats greedy where greedy is not minimal', () => {
  // debtors owe 400, 300, 300; creditors are owed 600 and 400
  const edges = [[0, 3, 40000], [1, 4, 30000], [2, 4, 30000]];
  const n = 5;
  const greedy = simplifyDebts(n, edges);
  const exact = minTransfersExact(n, edges);
  assertSettlesEveryone(n, edges, greedy);
  assertSettlesEveryone(n, edges, exact);
  assert.equal(exact.length, 3);
  assert.ok(greedy.length >= exact.length);
});

test('random trips: balanced, at most V-1 transfers, exact solver is minimal', () => {
  const rng = seededRng(42);
  for (let round = 0; round < 300; round++) {
    const nPeople = 2 + Math.floor(rng() * 9);
    const { members, expenses } = randomTrip(rng, nPeople, 1 + Math.floor(rng() * 25));
    const { n, edges } = buildDebtGraph(members, expenses);

    const net = netBalances(n, edges);
    assert.equal(net.reduce((a, b) => a + b, 0), 0, 'net balances sum to zero');

    const greedy = simplifyDebts(n, edges);
    assertSettlesEveryone(n, edges, greedy);
    const nonZero = net.filter(b => b !== 0).length;
    assert.ok(greedy.length <= Math.max(nonZero - 1, 0));

    const exact = minTransfersExact(n, edges);
    assertSettlesEveryone(n, edges, exact);
    assert.ok(exact.length <= greedy.length);
    if (nonZero <= 8) assert.equal(exact.length, bruteForceMinTransfers(net));
  }
});

test('exact splits and multiple payers are converted exactly', () => {
  const members = people(['A', 'B', 'C']);
  const expense = {
    amount: 1000,
    paidBy: [{ user: 'A', amount: 600 }, { user: 'B', amount: 400 }],
    splits: [{ user: 'A', amount: 100 }, { user: 'B', amount: 100 }, { user: 'C', amount: 800 }],
    splitType: 'exact'
  };
  const { n, edges } = buildDebtGraph(members, [expense]);
  assert.deepEqual(netBalances(n, edges), [-50000, -30000, 80000]);
});

test('members outside the trip are ignored', () => {
  const members = people(['A', 'B']);
  const { edges } = buildDebtGraph(members, [equal(300, 'A', ['A', 'B', 'ghost'])]);
  assert.deepEqual(edges, [[1, 0, 15000]]);
});
