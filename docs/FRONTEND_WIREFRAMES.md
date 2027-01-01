# LoomStack experience plan

![Staff and buyer desktop and phone screens](loomstack-preview.jpg)
Open [the prototype](../web/public/loomstack.html) locally after download or visit /loomstack.html on the Next.js dev server. Use the top bar to simulate the two audiences and companies. Resize below 760 px for the phone layouts. Fixtures only. No session, network requests, writes, or durable storage.

1. Establish shared navigation, company tokens and separate audience views. Discard drafts only after confirmation.
2. Build staff queues, inspection panels and mobile task cards. Keep purchasing and finance out of the buyer view.
3. Build showroom, saved designs, design details and review-only enquiries. Use CSS fabric samples until approved photography is available.
4. Check both brands and audiences at desktop and phone widths. Verify quantity validation, empty results and draft isolation.
5. Before live integration, obtain company membership from the authenticated session. Replace the simulation controls with authorised navigation. Reuse the web API proxy and Flutter client. Clear scoped state when company or account changes. Require server authorisation for each request.

## Flask contract map

Paths below are relative to /api/v1. The prototype uses illustrative records and labels, not a copy of production payloads.

| Screen | Route or boundary |
| --- | --- |
| Staff enquiries | GET /internal/sales/enquiries. Public catalogue leads use /catalogue/enquiries separately. |
| Stock | GET /inventory/availability. Use the server projection, never infer availability from published products. |
| Orders and purchasing | /sales/orders and /procurement/orders. Approval and reservation are distinct actions. |
| Billing and delivery | /sales/invoices and /dispatches. Invoice issue does not move stock. Delivery acknowledgement needs its own verified customer flow. |
| Showroom | GET /public/catalogue/{slug}/products and /public/catalogue/{slug}/products/{product_id}. Resolve the authorised design UUID before a portal enquiry. |
| Customer | /catalogue/favourites and /sales/enquiries require customer portal context. POST /sales/enquiries takes design_id, quantity and unit. METRE accepts fractional amounts. TAKA and ROLL require whole numbers. |
| Account and reporting | Confirm customer-safe order and document contracts, reporting scopes, MFA, notification delivery and profile APIs before wiring. Do not reuse staff endpoints for buyers. |

No live submission, authentication, push, offline sync or native Flutter changes in this design branch. Production review must cover permissions, failure and retry states, stale data and cross-company isolation. Never show a confirmed transaction before a successful server response.
