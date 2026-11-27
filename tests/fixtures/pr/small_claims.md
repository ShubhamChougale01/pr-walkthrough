# Claims for acme/uploader #123

- [C1] The upload retries up to three times before it gives up | ref: src/upload.py:43-61
- [W1] Uploads failed on flaky networks, so this adds a retry with a doubling delay | ref: description
- [W2] The delay doubles each time to avoid hammering the server | ref: commit-message | commit: aaaaaaa
- [C2] The tests cover the retry limit | ref: tests/test_upload.py:10-12, description

## To verify
- The PR does not say how long the first delay is.
