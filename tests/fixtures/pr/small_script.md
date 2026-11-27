# Add retry to upload

## Title card
Pull request one twenty three in acme uploader adds retry to upload. It changes three files, with forty three lines added and two removed, across two commits.

## Why
Uploads failed on flaky networks, so this adds a retry with a doubling delay. The delay doubles each time to avoid hammering the server.

## The change
In upload dot py, the new retry loop runs up to three times before it gives up. This is the part to read closely.

## Tests
The tests cover the retry limit. They live in test upload dot py.

## Summary
A small change with one risky spot, the retry loop in upload dot py. Check the retry limit first.
