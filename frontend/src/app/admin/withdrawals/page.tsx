// Admin withdrawals management page — filter and approve/reject user withdrawals
'use client';

import { useState } from 'react';
import { AdminLayout } from '@/components/admin/AdminLayout';
import { AdminAuthGuard } from '@/components/admin/AdminAuthGuard';
import { AdminTable, TableColumn } from '@/components/admin/AdminTable';
import { AdminBadge } from '@/components/admin/AdminBadge';
import { AdminFilters, FilterField } from '@/components/admin/AdminFilters';
import { AdminModal } from '@/components/admin/AdminModal';
import { useAdminWithdrawals } from '@/hooks/admin/useAdminWithdrawals';

export default function AdminWithdrawalsPage() {
  const { withdrawals, loading, error, filters, setFilters, approve, reverse } = useAdminWithdrawals();
  const [busyId, setBusyId] = useState<string | null>(null);
  const [reverseTarget, setReverseTarget] = useState<any | null>(null);
  const [reverseReason, setReverseReason] = useState('');
  const [modalError, setModalError] = useState<string | null>(null);

  const handleApprove = async (id: string) => {
    setBusyId(id);
    await approve(id);
    setBusyId(null);
  };

  const openReverseModal = (w: any) => {
    setReverseTarget(w);
    setReverseReason('');
    setModalError(null);
  };

  const closeReverseModal = () => {
    if (busyId) return;
    setReverseTarget(null);
    setReverseReason('');
    setModalError(null);
  };

  const submitReverse = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!reverseTarget) return;
    const cleanReason = reverseReason.trim();
    if (!cleanReason) {
      setModalError('Please enter a reason for reversing this withdrawal.');
      return;
    }
    setModalError(null);
    setBusyId(reverseTarget.id);
    const ok = await reverse(reverseTarget.id, cleanReason);
    setBusyId(null);
    if (ok) {
      setReverseTarget(null);
      setReverseReason('');
    } else {
      setModalError('Failed to reverse withdrawal. Please try again.');
    }
  };

  const filterFields: FilterField[] = [
    {
      key: 'asset',
      type: 'select',
      placeholder: 'All Assets',
      options: [
        { label: 'USD', value: 'USD' },
        { label: 'USDT', value: 'USDT' },
        { label: 'BTC', value: 'BTC' },
        { label: 'ETH', value: 'ETH' },
        { label: 'USDC', value: 'USDC' },
        { label: 'SOL', value: 'SOL' },
        { label: 'BNB', value: 'BNB' },
        { label: 'TRX', value: 'TRX' },
        { label: 'LTC', value: 'LTC' },
        { label: 'XRP', value: 'XRP' },
      ],
    },
    {
      key: 'status',
      type: 'select',
      placeholder: 'All Statuses',
      options: [
        { label: 'Awaiting Confirm', value: 'AWAITING_CONFIRMATION' },
        { label: 'Pending Approval', value: 'PENDING_APPROVAL' },
        { label: 'Processing', value: 'PROCESSING' },
        { label: 'Completed', value: 'COMPLETED' },
        { label: 'Reversed / Rejected', value: 'REJECTED' },
        { label: 'Cancelled', value: 'CANCELLED' },
      ],
    },
  ];

  const columns: TableColumn<any>[] = [
    {
      key: 'user',
      header: 'User',
      render: (w) => (
        <div className="flex flex-col">
          <span className="font-bold text-text-primary text-xs">{w.user_email || 'User'}</span>
          <span className="text-[10px] text-text-tertiary font-mono">{w.user_id?.slice(0, 8)}...</span>
        </div>
      ),
    },
    {
      key: 'amount',
      header: 'Amount',
      render: (w) => (
        <div className="flex flex-col text-right sm:text-left">
          <span className="font-black text-text-primary text-xs font-mono">{w.amount} {w.asset_symbol}</span>
          <span className="text-[10px] text-text-tertiary font-mono">Fee: {w.fee}</span>
        </div>
      ),
    },
    {
      key: 'destination',
      header: 'Destination',
      render: (w) => (
        <div className="flex items-center gap-2">
          <code className="text-[10px] bg-bg-tertiary px-1.5 py-0.5 rounded text-text-tertiary font-mono truncate max-w-[100px]">
            {w.destination_address}
          </code>
        </div>
      ),
    },
    { key: 'status', header: 'Status', render: (w) => <AdminBadge status={w.status} /> },
    { key: 'date', header: 'Requested', render: (w) => <span className="text-text-tertiary text-xs">{new Date(w.created_at).toLocaleDateString()}</span> },
    {
      key: 'actions',
      header: '',
      render: (w) => {
        const canReverse = ['AWAITING_CONFIRMATION', 'PENDING_2FA', 'PENDING_APPROVAL', 'PROCESSING', 'COMPLETED'].includes(w.status);
        const isBusy = busyId === w.id;
        return (
          <div className="flex items-center justify-end gap-2">
            {w.status === 'PENDING_APPROVAL' && (
              <button
                onClick={() => handleApprove(w.id)}
                disabled={isBusy}
                className="bg-color-primary text-bg-primary px-3 py-1.5 rounded-lg text-[10px] font-black uppercase tracking-widest hover:bg-color-primary-hover transition disabled:opacity-50"
              >
                {isBusy ? '...' : 'Approve'}
              </button>
            )}
            {canReverse && (
              <button
                onClick={() => openReverseModal(w)}
                disabled={isBusy}
                className="bg-bg-tertiary text-color-danger border border-color-danger/30 px-3 py-1.5 rounded-lg text-[10px] font-black uppercase tracking-widest hover:bg-color-danger/10 transition disabled:opacity-50"
              >
                Reverse
              </button>
            )}
          </div>
        );
      },
      className: 'text-right',
    },
  ];

  return (
    <AdminAuthGuard>
      <AdminLayout title="Withdrawals">
        {error && (
          <div className="mb-4 bg-color-danger/10 border border-color-danger/30 text-color-danger px-4 py-3 rounded-xl text-xs font-bold">
            {error}
          </div>
        )}
        <div className="mb-6">
          <AdminFilters
            fields={filterFields}
            values={filters}
            onChange={(k, v) => setFilters((prev) => ({ ...prev, [k]: v }))}
          />
        </div>

        <div className="bg-bg-secondary p-1 rounded-xl shadow-sm">
          <AdminTable
            columns={columns}
            data={withdrawals.filter(w => (!filters.asset || w.asset_symbol === filters.asset) && (!filters.status || w.status === filters.status))}
            loading={loading}
            emptyMessage="No withdrawals matching filters."
          />
        </div>

        <AdminModal
          isOpen={!!reverseTarget}
          onClose={closeReverseModal}
          title="Reverse Withdrawal & Refund Balance"
          size="md"
        >
          {reverseTarget && (
            <form onSubmit={submitReverse} className="space-y-5">
              <div className="bg-bg-tertiary border border-color-border rounded-xl p-4 space-y-2 text-xs">
                <div className="flex justify-between">
                  <span className="text-text-tertiary font-bold uppercase tracking-wider">User</span>
                  <span className="text-text-primary font-semibold">{reverseTarget.user_email || reverseTarget.user_id}</span>
                </div>
                <div className="flex justify-between">
                  <span className="text-text-tertiary font-bold uppercase tracking-wider">Amount</span>
                  <span className="text-color-primary font-mono font-bold">{reverseTarget.amount} {reverseTarget.asset_symbol}</span>
                </div>
                <div className="flex justify-between gap-4">
                  <span className="text-text-tertiary font-bold uppercase tracking-wider shrink-0">Destination</span>
                  <span className="text-text-secondary font-mono truncate">{reverseTarget.destination_address}</span>
                </div>
              </div>

              <div>
                <label htmlFor="reverse-reason" className="block text-xs font-bold uppercase tracking-wider text-text-secondary mb-2">
                  Reason for Reversal <span className="text-color-danger">*</span>
                </label>
                <textarea
                  id="reverse-reason"
                  value={reverseReason}
                  onChange={(e) => setReverseReason(e.target.value)}
                  placeholder="Enter reason (this will be emailed to the user, e.g. Incorrect wallet address or network mismatch)..."
                  rows={4}
                  className="w-full bg-bg-primary border border-color-border rounded-xl px-4 py-3 text-sm text-text-primary focus:outline-none focus:border-color-primary"
                  required
                />
                <p className="mt-1.5 text-[11px] text-text-tertiary">
                  The withdrawn amount will be refunded immediately to the user&apos;s balance and this reason will be sent to their email.
                </p>
              </div>

              {modalError && (
                <div className="bg-color-danger/10 border border-color-danger/30 text-color-danger px-3 py-2.5 rounded-lg text-xs">
                  {modalError}
                </div>
              )}

              <div className="flex justify-end gap-3 pt-2">
                <button
                  type="button"
                  onClick={closeReverseModal}
                  disabled={!!busyId}
                  className="px-4 py-2.5 rounded-xl border border-color-border text-text-secondary hover:text-text-primary text-xs font-bold uppercase tracking-wider transition disabled:opacity-50"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={!!busyId || !reverseReason.trim()}
                  className="px-5 py-2.5 rounded-xl bg-color-danger text-white text-xs font-black uppercase tracking-wider hover:opacity-90 transition disabled:opacity-50"
                >
                  {busyId ? 'Reversing...' : 'Reverse & Send Email'}
                </button>
              </div>
            </form>
          )}
        </AdminModal>
      </AdminLayout>
    </AdminAuthGuard>
  );
}
