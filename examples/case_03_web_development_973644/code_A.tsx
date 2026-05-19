import React, { useState } from "react";
import { CSSTransition, TransitionGroup } from "react-transition-group";

function Poll() {
  // Define the poll options and their initial vote counts
  const [pollOptions, setPollOptions] = useState([
    { name: "Option 1", votes: 0 },
    { name: "Option 2", votes: 0 },
    { name: "Option 3", votes: 0 },
  ]);

  // Define the selected option
  const [selectedOption, setSelectedOption] = useState(null);

  // Function to handle option selection
  const handleOptionSelect = (option) => {
    setSelectedOption(option);
  };

  // Function to handle voting
  const handleVote = () => {
    if (selectedOption !== null) {
      const updatedPollOptions = pollOptions.map((option) => {
        if (option.name === selectedOption.name) {
          return { ...option, votes: option.votes + 1 };
        }
        return option;
      });
      setPollOptions(updatedPollOptions);
      setSelectedOption(null);
    }
  };

  // Calculate the total votes
  const totalVotes = pollOptions.reduce((acc, option) => acc + option.votes, 0);

  return (
    <div className="max-w-md mx-auto p-4 mt-12 bg-white rounded-lg shadow-md">
      <h2 className="text-lg font-bold mb-4">Poll</h2>
      <ul>
        {pollOptions.map((option) => (
          <li
            key={option.name}
            className="py-2 cursor-pointer hover:bg-gray-100"
            onClick={() => handleOptionSelect(option)}
          >
            {option.name}
          </li>
        ))}
      </ul>
      <button
        className="bg-blue-500 hover:bg-blue-700 text-white font-bold py-2 px-4 rounded mt-4"
        onClick={handleVote}
        disabled={selectedOption === null}
      >
        Vote
      </button>
      <h2 className="text-lg font-bold mt-8">Results</h2>
      <TransitionGroup component="ul">
        {pollOptions.map((option) => (
          <CSSTransition
            key={option.name}
            timeout={500}
            classNames="vote"
          >
            <li>
              {option.name}: {option.votes} votes (
              {totalVotes === 0 ? 0 : (option.votes / totalVotes) * 100}%)
            </li>
          </CSSTransition>
        ))}
      </TransitionGroup>
      <style>
        {`
          .vote-enter {
            opacity: 0;
            transform: scale(0.5);
          }
          .vote-enter-active {
            opacity: 1;
            transform: scale(1);
            transition: all 0.5s;
          }
          .vote-leave {
            opacity: 1;
            transform: scale(1);
          }
          .vote-leave-active {
            opacity: 0;
            transform: scale(0.5);
            transition: all 0.5s;
          }
        `}
      </style>
    </div>
  );
}

export default Poll;