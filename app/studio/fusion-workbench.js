'use strict';

// Reuse the studio's own parameter validation, plot selection and navigation.
window.fusionWorkbench = (() => {
  function canOpen(report) {
    return Boolean(report?.workbench?.options?.length);
  }
  function open(report) {
    if (!canOpen(report)) return;
    const {note, options} = report.workbench;
    function show(i) {
      const x = options[i]?.params;
      if (!x) return;
      $('panel').close();
      const hash = researchRoutes.fragment(x, x.outcome, null);
      if (location.hash !== hash) location.hash = hash;
      else restorePage();
    }
    if (options.length === 1) return show(0);
    panel('选择复核窗口', '<p>' + esc(note) + '</p>' +
      options.map((option, i) => '<p><button type="button" data-review-window="' + i +
        '">' + icon('ChartLine') + ' ' + esc(option.label) + '</button></p>').join(''));
    $('inside').querySelectorAll('[data-review-window]').forEach(button => {
      button.onclick = () => show(Number(button.dataset.reviewWindow));
    });
  }
  return {canOpen, open};
})();
