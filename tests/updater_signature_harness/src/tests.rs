use super::*;
const DATA:&[u8]="synthetic updater verification fixture, not an installer".as_bytes();
const PUB:&str="dW50cnVzdGVkIGNvbW1lbnQ6IHN5bnRoZXRpYyB0ZXN0IHB1YmxpYyBrZXkKUldUcUc2UTNWR0tSYm1MQVhFT2R0dGtLVjhrNFFUckZ4NTRxMGN2R3NwejNBTy9WVXhWUmRmNTEK";
const OTHER_PUB:&str="dW50cnVzdGVkIGNvbW1lbnQ6IHN5bnRoZXRpYyB0ZXN0IHB1YmxpYyBrZXkKUldUcUc2UTNWR0tSYmpNMW5qVjlQdE9qTU42STlyYXNjK0pBT1haWDRGclNIbzRDSEw5eThldFUK";
const SIG:&str="dW50cnVzdGVkIGNvbW1lbnQ6IHN5bnRoZXRpYyB0ZXN0IHNpZ25hdHVyZQpSVVRxRzZRM1ZHS1JicElxVUVFMW90Zyt4N0pPTlIwbXNiY0taaFJrbFJ0MGJJS29kTW1vYllQejErRDZPcTFTY2VpVnRqWXZMR0ZobmFoZ1VXemtiUGFub0VRdGxsRTJ5QUU9CnRydXN0ZWQgY29tbWVudDogdGltZXN0YW1wOjEJZmlsZTpzeW50aGV0aWMuYmluCXZlcnNpb246MS4yLjMKK1kxa09seVZpYmFiSlVJWGFsTVA3eVJKUTQwNUZ3RzBCaml3YzJoaWhRSHdTUk1jQ21xVVNyOWNBdVNrcXJBS1RaQ1B2enZvc2ZWNE9pL1N6SkxNQlE9PQo=";
const BAD_SIG:&str="dW50cnVzdGVkIGNvbW1lbnQ6IHN5bnRoZXRpYyB0ZXN0IHNpZ25hdHVyZQpSVVRxRzZRM1ZHS1JicElxVUVFMW90Zyt4N0pPTlIwbXNiY0taaFJrbFJ0MGJJS29kTW1vYllQejErRDZPcTFTY2VpVnRqWXZMR0ZobmFoZ1VXemtiUGFub0VRdGxsRTJ5QUU9CnRydXN0ZWQgY29tbWVudDogdGltZXN0YW1wOjEJZmlsZTpzeW50aGV0aWMuYmluCXZlcnNpb246MS4yLjMKK0kxa09seVZpYmFiSlVJWGFsTVA3eVJKUTQwNUZ3RzBCaml3YzJoaWhRSHdTUk1jQ21xVVNyOWNBdVNrcXJBS1RaQ1B2enZvc2ZWNE9pL1N6SkxNQlE9PQo=";
const LEGACY:&str="dW50cnVzdGVkIGNvbW1lbnQ6IHN5bnRoZXRpYyB0ZXN0IHNpZ25hdHVyZQpSVVRxRzZRM1ZHS1JicElxVUVFMW90Zyt4N0pPTlIwbXNiY0taaFJrbFJ0MGJJS29kTW1vYllQejErRDZPcTFTY2VpVnRqWXZMR0ZobmFoZ1VXemtiUGFub0VRdGxsRTJ5QUU9CnRydXN0ZWQgY29tbWVudDogdGltZXN0YW1wOjEJZmlsZTpzeW50aGV0aWMuYmluCmllMzA2OHR4SXBBOHBnSWpEcjhrUlRxWkpEUlBmUGw5UlVWNjY3Vkd1NzRncVVGbFJFcTBUb1owdzhLRmRQeTViVVQyYzN1T2lBaUVQN2g3dDNUNUJ3PT0K";

#[test] fn valid_signed_payload(){assert!(verify_signature(DATA,SIG,PUB,"1.2.3",true).is_ok());}
#[test] fn modified_payload_rejected(){assert!(verify_signature(b"tampered",SIG,PUB,"1.2.3",true).is_err());}
#[test] fn forged_global_signature_rejected(){assert!(verify_signature(DATA,BAD_SIG,PUB,"1.2.3",true).is_err());}
#[test] fn wrong_key_rejected(){assert!(verify_signature(DATA,SIG,OTHER_PUB,"1.2.3",true).is_err());}
#[test] fn missing_signature_rejected(){assert!(verify_signature(DATA,"",PUB,"1.2.3",true).is_err());}
#[test] fn declared_version_mismatch_rejected(){assert!(matches!(verify_signature(DATA,SIG,PUB,"9.9.9",true),Err(Error::SignedVersionMismatch{..})));}
#[test] fn version_prefix_equivalence(){assert!(verify_signature(DATA,SIG,PUB,"v1.2.3",true).is_ok());}
#[test] fn legacy_signature_requires_explicit_policy(){assert!(matches!(verify_signature(DATA,LEGACY,PUB,"1.2.3",true),Err(Error::MissingSignedVersion)));assert!(verify_signature(DATA,LEGACY,PUB,"9.9.9",false).is_ok());}
