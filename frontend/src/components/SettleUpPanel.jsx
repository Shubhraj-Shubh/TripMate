import { useEffect, useState } from 'react';
import { SPLITMATE_API } from '../config/api';

// Shows the simplified "who pays whom" plan for a trip, computed by the
// backend's graph-based debt simplifier (GET /trips/:id/settlements).
export default function SettleUpPanel({ tripId, getToken, refreshKey }) {
  const [mode, setMode] = useState('greedy');
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      setLoading(true);
      setError('');
      try {
        const token = await getToken();
        const res = await fetch(`${SPLITMATE_API}/trips/${tripId}/settlements?mode=${mode}`, {
          headers: { Authorization: `Bearer ${token}` }
        });
        const body = await res.json();
        if (cancelled) return;
        if (!res.ok) throw new Error(body.message || 'Failed to load settlements');
        setData(body);
      } catch (err) {
        if (!cancelled) setError(err.message);
      } finally {
        if (!cancelled) setLoading(false);
      }
    };
    load();
    return () => { cancelled = true; };
    // getToken is left out on purpose: its identity can change between renders.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tripId, mode, refreshKey]);

  const stats = data?.stats;
  const nameOf = m => m?.name || m?.username || 'Member';
  const money = v => `₹${Number(v).toLocaleString('en-IN', { maximumFractionDigits: 2 })}`;

  return (
    <div className="card" style={{ marginBottom: '20px' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: '12px', flexWrap: 'wrap' }}>
        <div>
          <h3 style={{ fontSize: '1.2rem', fontWeight: 600, margin: 0 }}>Settle Up</h3>
          <p style={{ color: '#94a3b8', fontSize: '0.85rem', marginTop: '4px' }}>
            Debts are netted across the whole trip, so cycles cancel and the group needs at most one transfer fewer than the people involved.
          </p>
        </div>
        <div style={{ display: 'flex', gap: '8px' }}>
          <button
            className={`btn ${mode === 'greedy' ? 'btn-primary' : 'btn-secondary'}`}
            onClick={() => setMode('greedy')}
            title="Net balances + hash-map pairing + two pointers, O(V + E)"
          >
            Fast (O(V+E))
          </button>
          <button
            className={`btn ${mode === 'optimal' ? 'btn-primary' : 'btn-secondary'}`}
            onClick={() => setMode('optimal')}
            title="Exact minimum via bitmask DP over zero-sum groups (up to 16 people)"
          >
            Fewest transfers
          </button>
        </div>
      </div>

      {loading && !data && <p style={{ color: '#94a3b8', marginTop: '16px' }}>Calculating settlements…</p>}
      {error && <p style={{ color: '#ef4444', marginTop: '16px' }}>{error}</p>}

      {data && (
        <>
          {stats && stats.pairwiseDebts > 0 && (
            <div style={{ display: 'flex', gap: '24px', flexWrap: 'wrap', margin: '16px 0', fontSize: '0.9rem' }}>
              <div><span style={{ color: '#94a3b8' }}>Pairwise debts </span><strong>{stats.pairwiseDebts}</strong></div>
              <div><span style={{ color: '#94a3b8' }}>Transfers needed </span><strong>{stats.simplifiedTransfers}</strong></div>
              <div><span style={{ color: '#94a3b8' }}>Reduction </span><strong style={{ color: '#10b981' }}>{stats.reductionPercent}%</strong></div>
              <div><span style={{ color: '#94a3b8' }}>Algorithm </span><strong>{stats.algorithm}</strong> <span style={{ color: '#64748b' }}>{stats.complexity}</span></div>
            </div>
          )}

          {data.settlements.length === 0 ? (
            <p style={{ color: '#10b981', marginTop: '16px', fontWeight: 600 }}>Everyone is settled up.</p>
          ) : (
            <ul style={{ listStyle: 'none', padding: 0, margin: '8px 0 0', display: 'grid', gap: '8px' }}>
              {data.settlements.map((s, i) => (
                <li
                  key={`${s.from?._id}-${s.to?._id}-${i}`}
                  style={{ display: 'flex', justifyContent: 'space-between', gap: '12px', padding: '10px 14px', borderRadius: '8px', background: 'var(--bg-surface)', border: '1px solid var(--border-subtle)' }}
                >
                  <span>
                    <strong style={{ color: '#ef4444' }}>{nameOf(s.from)}</strong>
                    <span style={{ color: '#94a3b8' }}> pays </span>
                    <strong style={{ color: '#10b981' }}>{nameOf(s.to)}</strong>
                  </span>
                  <strong>{money(s.amount)}</strong>
                </li>
              ))}
            </ul>
          )}
        </>
      )}
    </div>
  );
}
