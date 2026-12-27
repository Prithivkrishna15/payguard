-- Listing days counts cases by status. Without this index the count reads every case.
CREATE INDEX review_case_progress ON review_case (day, status);
