import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { toast } from 'sonner';
import { useAuth } from '../../context/AuthContext';
import { api } from '../../services/api';

const OPTIONS = [
  { value: 'sigmoid', label: 'Freshness rule' },
  { value: 'dp', label: 'Inventory-aware plan' },
];

/**
 * Which markdown policy each store in the city uses. Admins can switch it;
 * everyone else sees it. The plan falls back to the freshness rule for any
 * product without enough sales history, and the queue says when it does.
 */
export default function StorePolicyPanel({ city }) {
  const { user } = useAuth();
  const isAdmin = user?.role === 'admin';
  const queryClient = useQueryClient();
  const { data, isError } = useQuery({
    queryKey: ['store-policies', city],
    queryFn: () => api.getStorePolicies(city),
    enabled: Boolean(city),
  });
  const mutation = useMutation({
    mutationFn: ({ storeId, policy }) => api.setStorePolicy(storeId, policy),
    onSuccess: (store) => {
      toast.success(`${store.store_name} now uses the ${OPTIONS.find((o) => o.value === store.markdown_policy)?.label.toLowerCase()}`);
      queryClient.invalidateQueries({ queryKey: ['store-policies', city] });
      queryClient.invalidateQueries({ queryKey: ['decision-queue', city] });
    },
    onError: (error) => toast.error(error?.response?.data?.error || error?.response?.data?.detail || 'Could not change the policy'),
  });

  const stores = data?.stores || [];
  if (isError || stores.length === 0) return null;

  return (
    <section className="rounded-2xl border border-white/[0.07] bg-white/[0.02] p-4">
      <h2 className="text-sm font-semibold text-white">Markdown policy by store</h2>
      <p className="mt-1 max-w-3xl text-xs leading-relaxed text-white/50">
        The freshness rule discounts by age alone. The inventory-aware plan also weighs units on hand and the product’s recent
        sales at this store; in simulation it left far less value on the table (docs/evaluation/markdown_policy.md).
        Each queue item shows what the other policy would suggest.
      </p>
      <ul className="mt-3 divide-y divide-white/[0.05]">
        {stores.map((store) => (
          <li key={store.store_id} className="flex flex-wrap items-center justify-between gap-2 py-2 text-xs">
            <span className="text-white/75">{store.store_name}</span>
            {isAdmin ? (
              <select
                aria-label={`Markdown policy for ${store.store_name}`}
                value={store.markdown_policy}
                disabled={mutation.isPending}
                onChange={(event) => mutation.mutate({ storeId: store.store_id, policy: event.target.value })}
                className="min-h-9 rounded-lg border border-white/10 bg-black/30 px-2 text-xs text-white outline-none focus:border-white/30"
              >
                {OPTIONS.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}
              </select>
            ) : (
              <span className="text-white/55">{OPTIONS.find((o) => o.value === store.markdown_policy)?.label}</span>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}
