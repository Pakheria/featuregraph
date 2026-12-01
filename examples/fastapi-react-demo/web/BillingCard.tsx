// @feature [DEMO-UI-BILLING] Billing charge button
// @depends [DEMO-CHARGE-ROUTE]
export const BillingCard = ({ amountCents }: { amountCents: number }) => (
  <section className="billing-card">
    <h3>Charge</h3>
    <p>{amountCents} cents</p>
  </section>
);
