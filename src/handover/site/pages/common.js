// Shared words for the seven pages. Synthetic data. Not for clinical use.
window.HANDOVER = {
  role(r) { return ({ intake: 'intake agent', pharmacist: 'pharmacist agent', discharge: 'discharge agent', billing: 'billing agent' })[r] || r; },
  // Who approved the lessons in this run: a script with a published rule, or a person.
  reviewer(D) {
    return D.meta.scripted
      ? 'A script stood in for the reviewer, who in the product is a hospital pharmacist.'
      : 'A person reviewed every proposed lesson.';
  },
  // The reviewer's name as the pages say it ("scripted reviewer v2" is the name in the run's ledger).
  who(name) { return String(name || '').replace(/^scripted reviewer v(\d+)$/i, 'the review script, version $1'); },
  foot(D) {
    return `Run ${D.run}: ${D.patients.length} synthetic admissions, run once with shared lessons and once without. ${this.reviewer(D)}`;
  },
};
