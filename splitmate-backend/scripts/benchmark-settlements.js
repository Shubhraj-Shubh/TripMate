// Measures how many transfers the settlement algorithms save on simulated trips.
//   npm run bench:settlements
//
// "Pairwise" = debts left after netting each pair separately (what the N x N
// balance matrix shows). "Greedy" = the O(V + E) simplifier used by the API.
// "Exact" = the bitmask-DP minimum (only for groups of up to 16).
const { buildDebtGraph, simplifyDebts, countPairwiseDebts, minTransfersExact } = require('../controllers/settlement');

function seededRng(seed) {
  let x = seed >>> 0;
  return () => {
    x = (x * 1664525 + 1013904223) >>> 0;
    return x / 2 ** 32;
  };
}

// Each expense: one random payer, a random group of at least two people sharing it.
function simulateTrip(rng, nPeople, nExpenses) {
  const members = Array.from({ length: nPeople }, (_, i) => ({ _id: `p${i}` }));
  const expenses = [];
  for (let e = 0; e < nExpenses; e++) {
    let between = members.filter(() => rng() < 0.6).map(m => m._id);
    if (between.length < 2) between = members.map(m => m._id);
    const payer = members[Math.floor(rng() * nPeople)]._id;
    const amount = Math.round((100 + rng() * 4900) * 100) / 100;
    expenses.push({ amount, paidBy: [{ user: payer, amount }], splitBetween: between, splitType: 'equal' });
  }
  return { members, expenses };
}

const scenarios = [
  [4, 10], [6, 15], [8, 25], [10, 30], [10, 60], [12, 60], [15, 60], [20, 100]
];
const TRIPS_PER_ROW = 200;
const rng = seededRng(2026);

console.log(`${TRIPS_PER_ROW} simulated trips per row\n`);
console.log('People | Expenses | Pairwise debts | Greedy | Exact | Greedy reduction | Rows >= 80%');
console.log('-------|----------|----------------|--------|-------|------------------|------------');

for (const [nPeople, nExpenses] of scenarios) {
  let pairwise = 0;
  let greedy = 0;
  let exact = 0;
  let exactRuns = 0;
  let atLeast80 = 0;

  for (let t = 0; t < TRIPS_PER_ROW; t++) {
    const { members, expenses } = simulateTrip(rng, nPeople, nExpenses);
    const { n, edges } = buildDebtGraph(members, expenses);
    const before = countPairwiseDebts(edges);
    const after = simplifyDebts(n, edges).length;
    pairwise += before;
    greedy += after;
    if (before > 0 && (before - after) / before >= 0.8) atLeast80++;

    if (nPeople <= 12) {
      exact += minTransfersExact(n, edges).length;
      exactRuns++;
    }
  }

  const avg = x => (x / TRIPS_PER_ROW).toFixed(1);
  const reduction = pairwise ? (((pairwise - greedy) / pairwise) * 100).toFixed(0) + '%' : '-';
  const exactCol = exactRuns ? (exact / exactRuns).toFixed(1) : 'skip';
  console.log(
    `${String(nPeople).padEnd(6)} | ${String(nExpenses).padEnd(8)} | ${avg(pairwise).padEnd(14)} | ` +
    `${avg(greedy).padEnd(6)} | ${exactCol.padEnd(5)} | ${reduction.padEnd(16)} | ${atLeast80}/${TRIPS_PER_ROW}`
  );
}
