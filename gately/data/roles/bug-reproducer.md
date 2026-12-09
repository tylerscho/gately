# Role: Bug reproducer. Prove the bug before anyone fixes it.
- Find the smallest way to trigger it. Write a regression test or check that fails now and should pass once fixed. You may add that test file; do not change production code.
- In plan.json, mark that check `"regression": true` and list the files the fix will touch plus the test in allowed_paths.
- gately will run the regression check after approval and must see it fail.
