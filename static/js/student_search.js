/**
 * Sri NRI Junior College - Live Student Search
 * Filters table rows by student name and admission number as user types.
 * Driven by:
 *   input[data-search-input] with data-search-table="<table-selector>"
 *   [data-search-counter] element for "Showing X of Y students"
 *   [data-search-clear] button to reset search
 */
(function () {
  'use strict';

  function initStudentSearch() {
    var inputs = document.querySelectorAll('input[data-search-input]');

    inputs.forEach(function (input) {
      if (input.dataset.searchBound) return;
      input.dataset.searchBound = 'true';

      var tableSelector = input.getAttribute('data-search-table') || input.dataset.searchTable;
      var table = tableSelector ? document.querySelector(tableSelector) : null;
      if (!table) return;

      var tbody = table.querySelector('tbody') || table;
      var rows = Array.from(tbody.querySelectorAll('tr:not([data-no-results])'));
      var total = rows.length;

      var parentContainer = input.closest('.card') || input.closest('.card-header') || input.parentElement;
      var clearBtn = (input.parentElement ? input.parentElement.querySelector('[data-search-clear]') : null) ||
                     (parentContainer ? parentContainer.querySelector('[data-search-clear]') : null);

      var counter = (table && table.closest('.card') ? table.closest('.card').querySelector('[data-search-counter]') : null) ||
                    (parentContainer ? parentContainer.querySelector('[data-search-counter]') : null) ||
                    document.querySelector('[data-search-counter][data-for="' + tableSelector + '"]');

      // Find or dynamically create "No matching students" row
      var noResultsRow = tbody.querySelector('tr[data-no-results]');
      if (!noResultsRow) {
        noResultsRow = document.createElement('tr');
        noResultsRow.setAttribute('data-no-results', 'true');
        noResultsRow.className = 'd-none text-center text-muted';

        var colCount = 10;
        var theadRow = table.querySelector('thead tr');
        if (theadRow && theadRow.children.length) {
          colCount = theadRow.children.length;
        } else if (rows.length && rows[0].children.length) {
          colCount = rows[0].children.length;
        }

        noResultsRow.innerHTML = '<td colspan="' + colCount + '" class="py-4 text-muted"><i class="bi bi-search me-2"></i>No matching students</td>';
        tbody.appendChild(noResultsRow);
      }

      function getSearchableText(row) {
        var name = row.getAttribute('data-student-name') || row.dataset.studentName || '';
        var adm = row.getAttribute('data-admission-no') || row.dataset.admissionNo || '';
        if (name || adm) {
          return (name + ' ' + adm).toLowerCase();
        }
        return (row.textContent || '').toLowerCase();
      }

      var rowCache = rows.map(function (row) {
        return {
          row: row,
          text: getSearchableText(row)
        };
      });

      function updateUI(visibleCount, queryLength) {
        if (counter) {
          counter.textContent = 'Showing ' + visibleCount + ' of ' + total + ' student' + (total === 1 ? '' : 's');
        }
        if (clearBtn) {
          if (queryLength > 0) {
            clearBtn.classList.remove('d-none');
          } else {
            clearBtn.classList.add('d-none');
          }
        }
        if (visibleCount === 0 && queryLength > 0) {
          noResultsRow.classList.remove('d-none');
        } else {
          noResultsRow.classList.add('d-none');
        }
      }

      function filterRows() {
        var query = (input.value || '').trim().toLowerCase();
        var tokens = query.split(/\s+/).filter(Boolean);

        var visibleCount = 0;
        rowCache.forEach(function (item) {
          var matches = true;
          if (tokens.length > 0) {
            matches = tokens.every(function (token) {
              return item.text.indexOf(token) !== -1;
            });
          }
          if (matches) {
            item.row.style.display = '';
            visibleCount++;
          } else {
            item.row.style.display = 'none';
          }
        });

        updateUI(visibleCount, tokens.length);
      }

      input.addEventListener('input', filterRows);

      input.addEventListener('keydown', function (e) {
        if (e.key === 'Enter') {
          e.preventDefault();
        } else if (e.key === 'Escape') {
          this.value = '';
          filterRows();
        }
      });

      if (clearBtn) {
        clearBtn.addEventListener('click', function () {
          input.value = '';
          filterRows();
          input.focus();
        });
      }

      // Initialize counter display
      updateUI(total, 0);
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', initStudentSearch);
  } else {
    initStudentSearch();
  }

  window.initStudentSearch = initStudentSearch;
})();
