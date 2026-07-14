# Test Results

## Verification examples (ground truth supplied in the assignment)

| Aircraft | MSN | Modifications | FAA-2025-23-53 | EASA-2025-0254 | Match |
|---|---|---|---|---|---|
| MD-11F | 48400 | None | AFFECTED | NOT_APPLICABLE | PASS |
| A320-214 | 4500 | mod 24591 (production) | NOT_APPLICABLE | NOT_AFFECTED | PASS |
| A320-214 | 4500 | None | NOT_APPLICABLE | AFFECTED | PASS |

## Test configurations

| Aircraft | MSN | Modifications | FAA-2025-23-53 | EASA-2025-0254 |
|---|---|---|---|---|
| MD-11 | 48123 | None | AFFECTED | NOT_APPLICABLE |
| DC-10-30F | 47890 | None | AFFECTED | NOT_APPLICABLE |
| Boeing 737-800 | 30123 | None | NOT_APPLICABLE | NOT_APPLICABLE |
| A320-214 | 5234 | None | NOT_APPLICABLE | AFFECTED |
| A320-232 | 6789 | mod 24591 (production) | NOT_APPLICABLE | NOT_AFFECTED |
| A320-214 | 7456 | SB A320-57-1089 Rev 04 | NOT_APPLICABLE | NOT_AFFECTED |
| A321-111 | 8123 | None | NOT_APPLICABLE | AFFECTED |
| A321-112 | 364 | mod 24977 (production) | NOT_APPLICABLE | NOT_AFFECTED |
| A319-100 | 9234 | None | NOT_APPLICABLE | NOT_APPLICABLE |
| MD-10-10F | 46234 | None | AFFECTED | NOT_APPLICABLE |

## Why (audit trail)

- **MD-11 / MSN 48123 / FAA-2025-23-53 -> AFFECTED**
  - Model 'MD-11' matches group '(c)(1) MD-11 family'.
  - No exclusion applies.
- **MD-11 / MSN 48123 / EASA-2025-0254 -> NOT_APPLICABLE**
  - Model 'MD-11' is not enumerated in any applicability group of EASA-2025-0254.
- **DC-10-30F / MSN 47890 / FAA-2025-23-53 -> AFFECTED**
  - Model 'DC-10-30F' matches group '(c)(3) DC-10 family'.
  - No exclusion applies.
- **DC-10-30F / MSN 47890 / EASA-2025-0254 -> NOT_APPLICABLE**
  - Model 'DC-10-30F' is not enumerated in any applicability group of EASA-2025-0254.
- **Boeing 737-800 / MSN 30123 / FAA-2025-23-53 -> NOT_APPLICABLE**
  - Model 'Boeing 737-800' is not enumerated in any applicability group of FAA-2025-23-53.
- **Boeing 737-800 / MSN 30123 / EASA-2025-0254 -> NOT_APPLICABLE**
  - Model 'Boeing 737-800' is not enumerated in any applicability group of EASA-2025-0254.
- **A320-214 / MSN 5234 / FAA-2025-23-53 -> NOT_APPLICABLE**
  - Model 'A320-214' is not enumerated in any applicability group of FAA-2025-23-53.
- **A320-214 / MSN 5234 / EASA-2025-0254 -> AFFECTED**
  - Model 'A320-214' matches group 'A320 clause'.
  - No exclusion applies.
- **A320-232 / MSN 6789 / FAA-2025-23-53 -> NOT_APPLICABLE**
  - Model 'A320-232' is not enumerated in any applicability group of FAA-2025-23-53.
- **A320-232 / MSN 6789 / EASA-2025-0254 -> NOT_AFFECTED**
  - Model 'A320-232' matches group 'A320 clause'.
  - Excluded: mod 24591 is embodied (production).
- **A320-214 / MSN 7456 / FAA-2025-23-53 -> NOT_APPLICABLE**
  - Model 'A320-214' is not enumerated in any applicability group of FAA-2025-23-53.
- **A320-214 / MSN 7456 / EASA-2025-0254 -> NOT_AFFECTED**
  - Model 'A320-214' matches group 'A320 clause'.
  - Excluded: service_bulletin A320-57-1089 R04 is embodied (in_service).
- **A321-111 / MSN 8123 / FAA-2025-23-53 -> NOT_APPLICABLE**
  - Model 'A321-111' is not enumerated in any applicability group of FAA-2025-23-53.
- **A321-111 / MSN 8123 / EASA-2025-0254 -> AFFECTED**
  - Model 'A321-111' matches group 'A321 clause'.
  - No exclusion applies.
- **A321-112 / MSN 364 / FAA-2025-23-53 -> NOT_APPLICABLE**
  - Model 'A321-112' is not enumerated in any applicability group of FAA-2025-23-53.
- **A321-112 / MSN 364 / EASA-2025-0254 -> NOT_AFFECTED**
  - Model 'A321-112' matches group 'A321 clause'.
  - Excluded: mod 24977 is embodied (production).
- **A319-100 / MSN 9234 / FAA-2025-23-53 -> NOT_APPLICABLE**
  - Model 'A319-100' is not enumerated in any applicability group of FAA-2025-23-53.
- **A319-100 / MSN 9234 / EASA-2025-0254 -> NOT_APPLICABLE**
  - Model 'A319-100' is not enumerated in any applicability group of EASA-2025-0254.
- **MD-10-10F / MSN 46234 / FAA-2025-23-53 -> AFFECTED**
  - Model 'MD-10-10F' matches group '(c)(2) MD-10 family'.
  - No exclusion applies.
- **MD-10-10F / MSN 46234 / EASA-2025-0254 -> NOT_APPLICABLE**
  - Model 'MD-10-10F' is not enumerated in any applicability group of EASA-2025-0254.
