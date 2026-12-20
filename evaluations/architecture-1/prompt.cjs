module.exports = ({ vars }) => JSON.stringify({
  message: vars.customer_message,
  history: [],
  context: {
    issue_type: null, order_selected: false, ticket_linked: false,
    escalation_choice: 'not_offered', pending_check: null, pending_item_name: null,
  },
});
