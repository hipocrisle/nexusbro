//! Explicit per-Super IANA selection. Never infer a timezone from IP or change TZ.
use std::{collections::HashSet,sync::OnceLock};
pub const MAX_ID_BYTES:usize=128;
const PREFIX:&str="--nb-timezone=";
fn ids()->&'static HashSet<String>{
    static IDS:OnceLock<HashSet<String>>=OnceLock::new();
    IDS.get_or_init(||{
        let parsed:serde_json::Value=serde_json::from_str(include_str!("../../src/timezoneIds.json")).expect("bundled IANA timezone catalog must be valid JSON");
        parsed["ids"].as_array().expect("bundled IANA timezone ids must be an array").iter()
            .map(|v|v.as_str().expect("bundled timezone id must be a string").to_owned()).collect()
    })
}
pub fn valid_id(id:&str)->bool{
    id.is_empty() || (id.len()<=MAX_ID_BYTES && id.is_ascii() && ids().contains(id))
}
/// Parse only our exact bounded flag; duplicate/bare flags never select system.
pub fn from_args<I,S>(args:I)->Result<String,&'static str>
where I:IntoIterator<Item=S>,S:AsRef<str>{
    let mut desired=None;
    for (index,arg) in args.into_iter().enumerate(){
        if index>=1024{return Err("too_many_arguments");}
        let arg=arg.as_ref();
        if arg=="--nb-timezone"{return Err("timezone_argument_missing_value");}
        if let Some(id)=arg.strip_prefix(PREFIX){
            if desired.is_some(){return Err("duplicate_timezone_argument");}
            if !valid_id(id){return Err("invalid_timezone_id");}
            desired=Some(id.to_owned());
        }
    }
    Ok(desired.unwrap_or_default())
}
pub fn navigation_allowed(timezone:&str,acknowledged:bool)->bool{
    timezone.is_empty()||acknowledged
}
#[cfg(test)]
mod tests{
    use super::*;
    #[test]fn validates_exact_bundled_ids_not_files_offsets_or_casefolds(){
        for id in ["","Asia/Almaty","Europe/Moscow","Etc/UTC"]{assert!(valid_id(id),"{id}");}
        for id in ["asia/almaty","Europe/NotAZone","../Europe/Moscow","/etc/localtime","UTC+05:00","Asia/Almaty\n"," Asia/Almaty","Asia/Almaty ","Россия/Москва"]{assert!(!valid_id(id),"{id}");}
        assert!(!valid_id(&"x".repeat(MAX_ID_BYTES+1)));
    }
    #[test]fn absent_and_empty_keep_system_but_bad_flags_do_not(){
        assert_eq!(from_args(["browser","--other=1"]).unwrap(),"");
        assert_eq!(from_args(["browser","--nb-timezone="]).unwrap(),"");
        assert_eq!(from_args(["browser","--nb-timezone=Asia/Almaty"]).unwrap(),"Asia/Almaty");
        for args in [vec!["--nb-timezone"],vec!["--nb-timezone=No/Such"],vec!["--nb-timezone=","--nb-timezone=Asia/Almaty"],vec!["--nb-timezone=Asia/Almaty","--nb-timezone=Asia/Almaty"]]{assert!(from_args(args).is_err());}
        assert!(from_args(std::iter::repeat("--other").take(1025)).is_err());
    }
    #[test]fn failed_missing_or_timed_out_ack_never_allows_custom_zone_navigation(){
        assert!(navigation_allowed("",false));
        assert!(navigation_allowed("",true));
        assert!(!navigation_allowed("Asia/Almaty",false));
        assert!(navigation_allowed("Asia/Almaty",true));
    }
}
