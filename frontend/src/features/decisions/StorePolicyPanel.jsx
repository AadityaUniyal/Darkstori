import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { Snowflake, Sparkles } from 'lucide-react';
import { toast } from 'sonner';
import { useAuth } from '../../context/AuthContext';
import { api } from '../../services/api';
import { Panel, Pill } from '../../components/ui/page';

const OPTIONS = [
  { value: 'sigmoid', label: 'Freshness rule', icon: Snowflake },
  { value: 'dp', label: 'Inventory-aware plan', icon: Sparkles },
];

// Share of markdowns whose depth is drawn from the guarded action set (the API caps it at 0.3).
const EXPLORATION = [0, 0.1, 0.2, 0.3];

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
    mutationFn: ({ storeId, policy, explorationRate }) => api.setStorePolicy(storeId, policy, explorationRate),
    onSuccess: (store) => {
      const exploring = store.exploration_rate > 0 ? `, exploring ${Math.round(store.exploration_rate * 100)}%` : '';
      toast.success(`${store.store_name} now uses the ${OPTIONS.find((o) => o.value === store.markdown_policy)?.label.toLowerCase()}${exploring}`);
      queryClient.invalidateQueries({ queryKey: ['store-policies', city] });
      queryClient.invalidateQueries({ queryKey: ['decision-queue', city] });
    },
    onError: (error) => toast.error(error?.response?.data?.error || error?.response?.data?.detail || 'Could not change the policy'),
  });

  const stores = data?.stores || [];
  if (isError) {
    return <Panel index="B" title="Markdown policy by store"><p className="text-xs text-coral-600 dark:text-coral-400">Could not load store policies.</p></Panel>;
  }
  if (stores.length === 0) return null;

  return (
    <Panel
      index="B"
      title="Markdown policy by store"
      description={`The freshness rule discounts by age alone. The inventory-aware plan also weighs stock on hand and recent sales.${isAdmin ? '' : ' Admins can switch a store’s policy.'}`}
    >
      <ul className="-my-1 divide-y divide-foreground/15">
        {stores.map((store) => {
          const option = OPTIONS.find((o) => o.value === store.markdown_policy) || OPTIONS[0];
          return (
            <li key={store.store_id} className="flex items-center justify-between gap-3 py-2.5">
              <span className="min-w-0">
                <span className="block truncate text-[13px] text-foreground">{store.store_name}</span>
                {!isAdmin && store.exploration_rate > 0 && (
                  <span className="block font-mono text-[10.5px] text-muted-foreground">
                    Exploring {Math.round(store.exploration_rate * 100)}% of markdowns
                  </span>
                )}
              </span>
              {isAdmin ? (
                <span className="flex shrink-0 gap-1.5">
                  <select
                    aria-label={`Markdown policy for ${store.store_name}`}
                    value={store.markdown_policy}
                    disabled={mutation.isPending}
                    onChange={(event) => mutation.mutate({ storeId: store.store_id, policy: event.target.value })}
                    className="h-8 border border-foreground/30 bg-background px-2 font-mono text-[11px] uppercase tracking-[0.06em] text-foreground outline-none focus:border-foreground disabled:opacity-50"
                  >
                    {OPTIONS.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
                  </select>
                  <select
                    aria-label={`Exploration rate for ${store.store_name}`}
                    title="Share of markdowns whose depth is drawn at random, so other policies can be evaluated"
                    value={store.exploration_rate ?? 0}
                    disabled={mutation.isPending}
                    onChange={(event) => mutation.mutate({
                      storeId: store.store_id, policy: store.markdown_policy, explorationRate: Number(event.target.value),
                    })}
                    className="h-8 border border-foreground/30 bg-background px-2 font-mono text-[11px] text-foreground outline-none focus:border-foreground disabled:opacity-50"
                  >
                    {EXPLORATION.map((rate) => (
                      <option key={rate} value={rate}>{rate ? `Explore ${rate * 100}%` : 'No exploring'}</option>
                    ))}
                  </select>
                </span>
              ) : (
                <Pill tone={option.value === 'dp' ? 'azure' : 'ink'} className="shrink-0">
                  <option.icon size={11} /> {option.label}
                </Pill>
              )}
            </li>
          );
        })}
      </ul>
    </Panel>
  );
}
