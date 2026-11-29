# Near Miss: the demo almost certified the wrong booking

Our browser recorder clicked “Run changed calendar” and waited for “Calendar updated.” The wait passed immediately. It was reading the previous run's success badge. The next assertion caught it: the recorder had grabbed the collision run again, even though the new experiment was supposed to push the meeting to Wednesday.

The fix was to capture the run ID from the actual start response, wait until the desk displays that ID, and verify the terminal receipt for that exact run. In the [desk recording](../demo/rebook-chat-demo.mp4), you can see the ID change. The [first receipt](../traces/chat-demo-collision/receipt.json) says Tuesday at 15:30; the [next one](../traces/chat-demo-counterfactual/receipt.json) says Wednesday at 15:00. Both receipts verify independently.

This was the same mistake the calendar write gate was built to prevent. A true observation can become stale between two steps. Bind a slot check to the transaction that writes it; bind a success badge to the run whose result you claim. Checking for the word “success” is weaker than checking what succeeded.

Draft for the optional Agentware Near Miss award. Publish as a public post, tag Hackathon Raptors, and follow the organizers’ process before December 7, 18:00 UTC.
