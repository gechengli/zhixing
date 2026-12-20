# Code signing policy draft

Candidate for SignPath Foundation review. Current local Windows candidates are unsigned.

Once accepted, publish the required SignPath.io and SignPath Foundation attribution on the project and download pages. Record names or team links for trusted authors, reviewers of outside contributions and release approvers. Before access is granted, verify MFA for each member on GitHub and SignPath.

Build reviewed source on controlled Windows CI, record the commit, package hashes and version, and require human approval for each signing request. Limit signing scope to the reviewed project-owned executables. Enforce ProductName Zhixing and version consistency in SignPath. Keep signing credentials in the signing facility. Attach privacy and uninstall information to the release.

Existing desktop users need one authenticated manual bootstrap to add the verified release repository and signer pins. Previous candidates and process tests are in the separate local stable47 record. The bootstrap there relied on official installation profiles and is not the fresh-install ZIP. Before signing that asset, reproduce it from the published source with only redistributable build inputs and verify both legacy profiles, certificate rotation, published asset selection and rollback. SignPath Authenticode alone does not supply the CMS release signing trust required by the updater.
