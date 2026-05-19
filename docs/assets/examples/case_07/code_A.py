import streamlit as st
import pandas as pd
import json

# Title of the application
st.title("JSONL File Viewer")

# File uploader
uploaded_file = st.file_uploader("Choose a JSONL file", type="jsonl")

# Initialize session state variables
if 'df' not in st.session_state:
    st.session_state.df = pd.DataFrame()
if 'current_index' not in st.session_state:
    st.session_state.current_index = 0

# Function to read JSONL file
def read_jsonl(file):
    data = []
    for line in file:
        data.append(json.loads(line))
    return pd.DataFrame(data)

# Read file if uploaded
if uploaded_file is not None:
    st.session_state.df = read_jsonl(uploaded_file)
    st.success("File loaded successfully!")

# Check if DataFrame is not empty
if not st.session_state.df.empty:
    # Navigation buttons
    col1, col2 = st.columns(2)
    if col1.button("Previous"):
        if st.session_state.current_index > 0:
            st.session_state.current_index -= 1
    if col2.button("Next"):
        if st.session_state.current_index < len(st.session_state.df) - 1:
            st.session_state.current_index += 1

    # Display current record
    current_record = st.session_state.df.iloc[st.session_state.current_index]
    st.subheader(f"Record {st.session_state.current_index + 1} of {len(st.session_state.df)}")
    st.write(f"**Text:** {current_record['text']}")
    st.code(current_record['code'], language='python')
    st.write(f"**Task ID:** {current_record['task_id']}")
    st.write(f"**Test Setup Code:** {current_record['test_setup_code']}")
    st.write("**Test List:**")
    for test in current_record['test_list']:
        st.write(f"- {test}")
    st.write("**Challenge Test List:**")
    for challenge_test in current_record['challenge_test_list']:
        st.write(f"- {challenge_test}")
else:
    st.info("Please upload a JSONL file to get started.")