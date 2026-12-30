# Prod workbook: close System Flagging tickets

You will start a temporary pod on production, copy the script into it, do a dry run, close the tickets and delete the pod.

**Rules**

- Do the steps in order, in **one terminal window**. Later steps use the variables from step 1.
- Compare the result with "Expected" after every step. If it differs, stop and check "Problems" at the end.
- Steps 1-4 change no HOPE data. **Step 5 closes tickets on production.**

## 0. Before you start

You need:

- [ ] **the CO's written OK to close these tickets as "not a match".** The first check on production showed that they were
      never reopened: they are new tickets, and 98% were created by the sanction list sync on 15 July 2026. The CO's earlier
      review may not cover them
- [ ] a successful run of `LOCAL_PLAYBOOK.md`
- [ ] `kubectl` logged in to the production cluster, with rights to create, exec into and delete pods
- [ ] a computer that won't go to sleep during step 5
- [ ] a time well away from midnight server time: the sanction list sync runs every night at 00:00 and can add tickets

| Value | What it is | Fill in |
|---|---|---|
| `NS` | Kubernetes namespace of the production HOPE backend | |
| `POD` | Name for the temporary pod: lowercase letters, digits and dashes, eg `adhoc-close-tickets-<ticket>` | |
| `EMAIL` | Existing HOPE production user, shown as the person who closed the tickets | |

The business area is `somalia` and the programme code is `0-b9`.

## 1. Set the variables

Go to the root of the HOPE repo. Fill in the quotes, then run:

```bash
export NS=""
export POD=""
export EMAIL=""
```

```bash
export BA="somalia"
export PROGRAM="0-b9"
export WORK="$HOME/hope-close-tickets/$POD"
export SCRIPT="src/hope/one_time_scripts/close_system_flagging_tickets.py"
mkdir -p "$WORK"
for name in NS POD EMAIL; do [ -n "$(printenv $name)" ] || echo "STOP: $name is empty"; done
[ -f "$SCRIPT" ] || echo "STOP: wrong folder or wrong branch, the script was not found"
kubectl config current-context
kubectl -n "$NS" get deploy
```

**Expected:** no `STOP` line, the name of the **production** cluster, and a list of deployments that includes the HOPE
backend.

If you close the terminal at any point, run this whole step again with the same values, then carry on.

## 2. Check the configuration and create the pod

```bash
kubectl -n "$NS" get deploy -o jsonpath='{.items[*].spec.template.spec.containers[?(@.name=="backend")].envFrom}'; echo
```

**Expected:** the output contains all three of these. If any is missing or named differently, stop.

- `"secretRef":{"name":"hope-core-backend"}`
- `"configMapRef":{"name":"hope-core-backend"}`
- `"secretRef":{"name":"keyvault-secret"}`

Find the image that production runs now:

```bash
export IMAGE="$(kubectl -n "$NS" get deploy -o jsonpath='{.items[*].spec.template.spec.containers[?(@.name=="backend")].image}' | awk '{print $1}')"
echo "$IMAGE"
```

**Expected:** one image name with a version. If the line is empty, stop.

Create the pod. It gets no traffic, and it is stopped automatically **4 hours** after it starts.

```bash
kubectl -n "$NS" create -f - <<EOF
apiVersion: v1
kind: Pod
metadata:
  name: $POD
spec:
  restartPolicy: Never
  activeDeadlineSeconds: 14400
  containers:
    - name: backend
      image: $IMAGE
      command: ["/bin/sh", "-c", "sleep infinity"]
      resources:
        requests: {cpu: 250m, memory: 512Mi}
        limits: {cpu: "1", memory: 2Gi}
      envFrom:
        - secretRef: {name: hope-core-backend}
        - configMapRef: {name: hope-core-backend}
        - secretRef: {name: keyvault-secret}
EOF
```

```bash
kubectl -n "$NS" wait --for=condition=Ready "pod/$POD" --timeout=180s
```

**Expected:** `pod/<name> created`, then `condition met`.

## 3. Copy the script

```bash
export HOPE_DIR="$(kubectl -n "$NS" exec "$POD" -- python -c 'import hope, os; print(os.path.dirname(hope.__file__))')"
echo "$HOPE_DIR"
```

**Expected:** a path that ends with `/hope`. If the line is empty, stop.

```bash
kubectl -n "$NS" cp "$SCRIPT" "$POD:$HOPE_DIR/one_time_scripts/close_system_flagging_tickets.py"
```

```bash
shasum -a 256 "$SCRIPT"
kubectl -n "$NS" exec "$POD" -- sha256sum "$HOPE_DIR/one_time_scripts/close_system_flagging_tickets.py"
```

**Expected:** both lines start with the same code. If not, copy again.

```bash
kubectl -n "$NS" exec "$POD" -- django-admin shell -c "import hope.one_time_scripts.close_system_flagging_tickets; print('import check OK')"
```

**Expected:** the last line is `import check OK`.

## 4. Dry run (writes nothing)

```bash
kubectl -n "$NS" exec "$POD" -- django-admin shell -c "
from hope.one_time_scripts.close_system_flagging_tickets import dry_run
dry_run('$BA', '$PROGRAM')
" 2>&1 | tee "$WORK/dry_run.log"
```

| Line in the report | Must be |
|---|---|
| `Programme` | the programme from the ticket, in Somalia |
| `Open` | about 105,477, the number seen in the first check |
| `Skipped (approved)` | tickets approved as a **real** match. They stay open, so tell the ticket owner how many there are |
| `WOULD BE CLOSED` | `Open` minus `Skipped` |
| `By creation date` | only days the CO's OK covers |

**Stop here.** Send the report to the ticket owner and continue only after a clear "go".

## 5. Close the tickets

> This changes production. Check the values once more.

Put the `WOULD BE CLOSED` number in the quotes:

```bash
export EXPECTED=""
```

```bash
echo "$(kubectl config current-context) | $NS | $POD | $BA | $PROGRAM | $EMAIL | $EXPECTED"
```

```bash
kubectl -n "$NS" exec "$POD" -- env PYTHONUNBUFFERED=1 django-admin shell -c "
from hope.one_time_scripts.close_system_flagging_tickets import close_tickets
close_tickets('$BA', '$PROGRAM', '$EMAIL', expected_count=$EXPECTED)
" 2>&1 | tee -a "$WORK/close.log"
```

Progress is printed after every 1,000 tickets. It took just over a minute locally; production may be slower.

**Expected at the end:** `Closed <EXPECTED>. Still left to close: 0`

- **`Expected ... tickets but found ...`:** nothing was changed. Tickets were added or closed since the dry run. Go back to
  step 4.
- **An error or a dropped connection:** the finished batches are saved and the rest is untouched. First check whether the run
  is still working in the pod:

  ```bash
  kubectl -n "$NS" exec "$POD" -- sh -c 'grep -al "django-admi[n]" /proc/[0-9]*/cmdline'
  ```

  If it prints any `/proc/...` line, wait until it prints nothing. Then repeat step 4 and step 5 with the new number.

## 6. Check in HOPE

1. Repeat the step 4 command. **Expected:** `WOULD BE CLOSED: 0`.
2. Open the programme in HOPE and go to Grievance, system-generated tickets. Only the approved System Flagging tickets are
   still open.
3. Open 3 closed tickets. Each has an Activity Log entry with its old status and Closed, made by `EMAIL`.

The next sanction list sync may mark some of these people as a possible match again. It doesn't create a second ticket for
the same person and sanction list entry.

## 7. Clean up

```bash
kubectl -n "$NS" delete pod "$POD"
```

**Expected:** `pod "<name>" deleted`.

Send the ticket owner the number of closed and skipped tickets.

## 8. Rollback (only if the ticket owner asks for it)

This reopens only the tickets closed by the script, with their old status, and restores the possible-match flags. The old
values are stored in the database, so it works even after the pod is deleted: do steps 1-3 again first.

```bash
kubectl -n "$NS" exec "$POD" -- env PYTHONUNBUFFERED=1 django-admin shell -c "
from hope.one_time_scripts.close_system_flagging_tickets import rollback_tickets
rollback_tickets('$BA', '$PROGRAM', '$EMAIL')
" 2>&1 | tee -a "$WORK/rollback.log"
```

**Expected at the end:** `Reopened <number>. Still left to roll back: 0`. If it stops halfway, run the same command again.
Then repeat step 4 and compare it with `$WORK/dry_run.log`. Finish with step 7.

## Problems

| You see | What to do |
|---|---|
| `Forbidden` or `Unauthorized` | Log in to the cluster again. If it stays, you don't have the rights: ask for them |
| `pods "<name>" already exists` | A pod from an earlier try is there. If it's yours, delete it (step 7) and try again |
| Pod isn't ready after 3 minutes | Run `kubectl -n "$NS" describe pod "$POD"` and send the last lines to the ticket owner |
| `container not found` or the pod is `Failed` | The 4-hour limit passed. Delete the pod and repeat steps 2-4 |
| `Program matching query does not exist` | `BA` or `PROGRAM` is wrong |
| `User matching query does not exist` | `EMAIL` isn't a HOPE production user |
| `column ... does not exist` or an import error | The script doesn't fit the version on production. Stop and tell the developer |
