import type { EnterpriseBudget } from "./contracts.generated";
import { financialAmount } from "./enterpriseInsightsModel";

type Amounts = Pick<EnterpriseBudget, "limit" | "reserved" | "usage" | "currency">
  & Partial<Pick<EnterpriseBudget, "committed_balance" | "remaining_balance" | "uncertain_liability" | "priced_usage_estimate">>;

export function BudgetAmounts({ budget }: { budget: Amounts }) {
  return <div className="enterprise-budget-amounts">
    <span>Limit: {financialAmount(budget.limit, budget.currency)}</span>
    <span>Reserved: {financialAmount(budget.reserved, budget.currency)}</span>
    <span>Committed budget: {financialAmount(budget.committed_balance ?? budget.usage, budget.currency)}</span>
    <span>Remaining allowance: {financialAmount(budget.remaining_balance ?? null, budget.currency)}</span>
    <span>Uncertain liability: {financialAmount(budget.uncertain_liability ?? null, budget.currency)}</span>
    <span>Priced usage estimate: {financialAmount(budget.priced_usage_estimate ?? null, budget.currency)}</span>
    <small className="operations-subtext">Committed budget can include conservative amounts for uncertain outcomes. It does not establish measured provider usage or a final invoice.</small>
    <small className="operations-subtext">Uncertain liability and priced usage are parts of the committed balance. They are not added to it.</small>
  </div>;
}
